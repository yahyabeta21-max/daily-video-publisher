from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional, Sequence

import cloudinary
import cloudinary.api
import cloudinary.uploader
import requests

BUFFER_API_URL = "https://api.buffer.com"

SOURCE_FOLDER = (os.getenv("SOURCE_CLOUDINARY_PREFIX") or "daily_video_publisher/inputs").strip().strip("/")
PROCESSING_FOLDER = (os.getenv("PROCESSING_CLOUDINARY_PREFIX") or "daily_video_publisher/processing").strip().strip("/")
PLATFORMS = [p.strip().lower() for p in (os.getenv("BUFFER_PLATFORMS") or "tiktok,instagram").split(",") if p.strip()]
POST_TEXT = os.getenv("POST_TEXT") or ""

ENV_CHANNEL_IDS = {
    "tiktok": "BUFFER_TIKTOK_CHANNEL_ID",
    "instagram": "BUFFER_INSTAGRAM_CHANNEL_ID",
}


def env(name: str, required: bool = False) -> str:
    value = (os.getenv(name) or "").strip()
    if required and not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def configure_cloudinary() -> None:
    cloudinary.config(
        cloud_name=env("CLOUDINARY_CLOUD_NAME", required=True),
        api_key=env("CLOUDINARY_API_KEY", required=True),
        api_secret=env("CLOUDINARY_API_SECRET", required=True),
        secure=True,
    )


def list_source_videos() -> List[Dict[str, Any]]:
    result = cloudinary.api.resources_by_asset_folder(
        SOURCE_FOLDER,
        max_results=100,
        direction="asc",
    )
    resources = [
        r for r in (result.get("resources") or [])
        if str(r.get("resource_type") or "").lower() == "video"
    ]
    resources.sort(key=lambda x: (x.get("created_at") or "", x.get("public_id") or ""))
    return resources


def claim_video(resource: Dict[str, Any]) -> Dict[str, Any]:
    public_id = str(resource["public_id"])
    print(f"CLAIM: '{SOURCE_FOLDER}' -> '{PROCESSING_FOLDER}' | public_id={public_id}", flush=True)
    updated = cloudinary.uploader.explicit(
        public_id,
        resource_type="video",
        type="upload",
        asset_folder=PROCESSING_FOLDER,
    )
    claimed = dict(resource)
    claimed.update(updated or {})
    claimed["public_id"] = public_id
    claimed["asset_folder"] = PROCESSING_FOLDER
    return claimed


def buffer_graphql(api_key: str, query: str, variables: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    r = requests.post(
        BUFFER_API_URL,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json={"query": query, "variables": variables or {}},
        timeout=60,
    )
    try:
        data = r.json()
    except Exception:
        raise RuntimeError(f"Buffer returned non-JSON ({r.status_code}): {r.text[:500]}")
    if r.status_code != 200:
        raise RuntimeError(f"Buffer HTTP {r.status_code}: {data}")
    if data.get("errors"):
        raise RuntimeError(f"Buffer GraphQL error: {data['errors']}")
    return data


def list_channels(api_key: str) -> List[Dict[str, Any]]:
    org_query = """
    query GetOrganizations {
      account {
        organizations { id name }
      }
    }
    """
    org_data = buffer_graphql(api_key, org_query)
    orgs = (((org_data.get("data") or {}).get("account") or {}).get("organizations") or [])
    out: List[Dict[str, Any]] = []

    channels_query = """
    query GetChannels($orgId: OrganizationId!) {
      channels(input: { organizationId: $orgId }) {
        id
        name
        displayName
        service
        isDisconnected
        isLocked
      }
    }
    """

    for org in orgs:
        org_id = org.get("id")
        if not org_id:
            continue
        ch_data = buffer_graphql(api_key, channels_query, {"orgId": org_id})
        for ch in ((ch_data.get("data") or {}).get("channels") or []):
            item = dict(ch)
            item["organizationId"] = org_id
            out.append(item)
    return out


def resolve_channel(channels: Sequence[Dict[str, Any]], service: str) -> str:
    explicit = (os.getenv(ENV_CHANNEL_IDS.get(service, "")) or "").strip()
    if explicit:
        return explicit

    matches = [
        c for c in channels
        if str(c.get("service") or "").lower() == service
        and not c.get("isDisconnected")
        and not c.get("isLocked")
    ]
    if len(matches) == 1:
        ch = matches[0]
        print(f"CHANNEL {service}: {ch.get('displayName') or ch.get('name')} ({ch.get('id')})", flush=True)
        return str(ch["id"])

    if not matches:
        raise RuntimeError(f"No active {service} channel found in Buffer.")

    raise RuntimeError(
        f"Multiple active {service} channels found. Set {ENV_CHANNEL_IDS[service]} in CircleCI."
    )


def service_metadata(service: str) -> Optional[Dict[str, Any]]:
    if service == "instagram":
        return {
            "instagram": {
                "type": "reel",
                "shouldShareToFeed": True,
            }
        }
    return None


def create_buffer_video_post(
    api_key: str,
    channel_id: str,
    service: str,
    video_url: str,
    text: str,
) -> Dict[str, Any]:
    mutation = """
    mutation CreateVideoPost($input: CreatePostInput!) {
      createPost(input: $input) {
        ... on PostActionSuccess {
          post {
            id
            text
            status
            shareMode
            dueAt
          }
        }
        ... on MutationError {
          message
        }
      }
    }
    """

    post_input: Dict[str, Any] = {
        "text": text,
        "channelId": channel_id,
        "schedulingType": "automatic",
        "mode": "shareNow",
        "assets": [
            {
                "video": {
                    "url": video_url,
                    "metadata": {"thumbnailOffset": 1000},
                }
            }
        ],
    }

    metadata = service_metadata(service)
    if metadata:
        post_input["metadata"] = metadata

    data = buffer_graphql(api_key, mutation, {"input": post_input})
    result = ((data.get("data") or {}).get("createPost") or {})
    if result.get("message") and not result.get("post"):
        raise RuntimeError(f"Buffer createPost failed for {service}: {result.get('message')}")
    post = result.get("post")
    if not post:
        raise RuntimeError(f"Unexpected Buffer response for {service}: {data}")
    return post


def main() -> int:
    api_key = env("BUFFER_API_KEY", required=True)
    configure_cloudinary()

    if set(PLATFORMS) != {"tiktok", "instagram"}:
        raise RuntimeError("BUFFER_PLATFORMS must be exactly: tiktok,instagram")

    videos = list_source_videos()
    if not videos:
        print(f"QUEUE EMPTY: no videos in '{SOURCE_FOLDER}'", flush=True)
        return 0

    chosen = videos[0]
    claimed: Dict[str, Any] = {}

    try:
        claimed = claim_video(chosen)

        video_url = (claimed.get("secure_url") or chosen.get("secure_url") or "").strip()
        if not video_url:
            raise RuntimeError("Cloudinary video has no secure_url.")

        print(f"VIDEO: {claimed.get('public_id')}", flush=True)

        channels = list_channels(api_key)
        resolved = {service: resolve_channel(channels, service) for service in PLATFORMS}

        successes: Dict[str, Dict[str, Any]] = {}
        failures: Dict[str, str] = {}

        for service in PLATFORMS:
            try:
                print(f"PUBLISHING -> {service}", flush=True)
                post = create_buffer_video_post(
                    api_key=api_key,
                    channel_id=resolved[service],
                    service=service,
                    video_url=video_url,
                    text=POST_TEXT,
                )
                successes[service] = post
                print(f"SUCCESS {service}: {post.get('id')}", flush=True)
            except Exception as exc:
                failures[service] = str(exc)
                print(f"FAILED {service}: {exc}", flush=True)

        print(json.dumps({"success": successes, "failures": failures}, ensure_ascii=False, indent=2))

        if failures or len(successes) != 2:
            raise RuntimeError(
                "Not all platforms published successfully. "
                "Source is left in processing for manual review."
            )

        result = cloudinary.uploader.destroy(
            str(claimed["public_id"]),
            resource_type="video",
            type="upload",
            invalidate=True,
        )
        print(f"SOURCE DELETE RESULT: {result}", flush=True)
        print("JOB SUCCESS ✅", flush=True)
        return 0

    except Exception as exc:
        print(f"JOB FAILED ❌: {exc}", flush=True)
        if claimed:
            print(
                f"IMPORTANT: video left in '{PROCESSING_FOLDER}' for manual review. "
                "Do not blindly retry if one platform already published.",
                flush=True,
            )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
