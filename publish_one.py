from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set

import requests

BUFFER_API_URL = "https://api.buffer.com"
GITHUB_API_URL = "https://api.github.com"

PLATFORMS = [p.strip().lower() for p in (os.getenv("BUFFER_PLATFORMS") or "tiktok,instagram,youtube").split(",") if p.strip()]
POST_TEXT = os.getenv("POST_TEXT") or ""
RELEASE_TAG = (os.getenv("GITHUB_RELEASE_TAG") or "queue-v1").strip()
YOUTUBE_CATEGORY_ID = (os.getenv("YOUTUBE_CATEGORY_ID") or "24").strip()
YOUTUBE_PRIVACY = (os.getenv("YOUTUBE_PRIVACY") or "public").strip().lower()
YOUTUBE_MADE_FOR_KIDS = (os.getenv("YOUTUBE_MADE_FOR_KIDS") or "0").strip() == "1"

ENV_CHANNEL_IDS = {
    "tiktok": "BUFFER_TIKTOK_CHANNEL_ID",
    "instagram": "BUFFER_INSTAGRAM_CHANNEL_ID",
    "youtube": "BUFFER_YOUTUBE_CHANNEL_ID",
}

VIDEO_EXTS = {".mp4", ".mov", ".mpg", ".mpeg", ".avi", ".webm"}


def env(name: str, required: bool = False) -> str:
    value = (os.getenv(name) or "").strip()
    if required and not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def github_repo() -> str:
    explicit = env("GITHUB_REPOSITORY")
    if explicit:
        return explicit
    owner = env("CIRCLE_PROJECT_USERNAME")
    repo = env("CIRCLE_PROJECT_REPONAME")
    if owner and repo:
        return f"{owner}/{repo}"
    return "yahyabeta21-max/daily-video-publisher"


def github_headers() -> Dict[str, str]:
    return {
        "Authorization": f"Bearer {env('GITHUB_TOKEN', required=True)}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def github_get_release() -> Dict[str, Any]:
    url = f"{GITHUB_API_URL}/repos/{github_repo()}/releases/tags/{RELEASE_TAG}"
    r = requests.get(url, headers=github_headers(), timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"GitHub release lookup failed ({r.status_code}): {r.text[:500]}")
    return r.json()


def parse_sent_label(label: str) -> Set[str]:
    label = (label or "").strip().lower()
    if label == "published":
        return set(PLATFORMS)
    if not label.startswith("sent:"):
        return set()
    return {p.strip() for p in label[5:].split(",") if p.strip()}


def list_queue_assets(release: Dict[str, Any]) -> List[Dict[str, Any]]:
    assets = []
    for asset in release.get("assets") or []:
        name = str(asset.get("name") or "")
        if Path(name).suffix.lower() not in VIDEO_EXTS:
            continue
        if str(asset.get("label") or "").strip().lower() == "published":
            continue
        assets.append(asset)
    assets.sort(key=lambda a: (a.get("created_at") or "", a.get("id") or 0))
    return assets


def update_asset_label(asset_id: int, label: str) -> None:
    url = f"{GITHUB_API_URL}/repos/{github_repo()}/releases/assets/{asset_id}"
    r = requests.patch(url, headers=github_headers(), json={"label": label}, timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"GitHub asset state update failed ({r.status_code}): {r.text[:500]}")


def buffer_graphql(api_key: str, query: str, variables: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    r = requests.post(
        BUFFER_API_URL,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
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
    org_data = buffer_graphql(api_key, """
    query GetOrganizations { account { organizations { id name } } }
    """)
    orgs = (((org_data.get("data") or {}).get("account") or {}).get("organizations") or [])
    out: List[Dict[str, Any]] = []
    q = """
    query GetChannels($orgId: OrganizationId!) {
      channels(input: { organizationId: $orgId }) {
        id name displayName service isDisconnected isLocked
      }
    }
    """
    for org in orgs:
        org_id = org.get("id")
        if org_id:
            data = buffer_graphql(api_key, q, {"orgId": org_id})
            out.extend((data.get("data") or {}).get("channels") or [])
    return out


def resolve_channel(channels: Sequence[Dict[str, Any]], service: str) -> str:
    explicit = (os.getenv(ENV_CHANNEL_IDS[service]) or "").strip()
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
    raise RuntimeError(f"Multiple active {service} channels found. Set {ENV_CHANNEL_IDS[service]} in CircleCI.")


def youtube_title_from_filename(filename: str) -> str:
    title = Path(filename).stem
    title = re.sub(r"_+", " ", title)
    title = re.sub(r"\s+", " ", title).strip()
    title = title.replace("<", "").replace(">", "")
    return (title or "Short video")[:100].rstrip()


def service_metadata(service: str, filename: str) -> Optional[Dict[str, Any]]:
    if service == "instagram":
        return {"instagram": {"type": "reel", "shouldShareToFeed": True}}
    if service == "youtube":
        return {
            "youtube": {
                "type": "short",
                "title": youtube_title_from_filename(filename),
                "categoryId": YOUTUBE_CATEGORY_ID,
                "privacy": YOUTUBE_PRIVACY,
                "madeForKids": YOUTUBE_MADE_FOR_KIDS,
                "embeddable": True,
                "notifySubscribers": True,
            }
        }
    return None


def create_buffer_video_post(api_key: str, channel_id: str, service: str, video_url: str, filename: str) -> Dict[str, Any]:
    mutation = """
    mutation CreateVideoPost($input: CreatePostInput!) {
      createPost(input: $input) {
        ... on PostActionSuccess { post { id text status shareMode dueAt } }
        ... on MutationError { message }
      }
    }
    """
    video: Dict[str, Any] = {"url": video_url}
    if service in {"instagram", "tiktok"}:
        video["metadata"] = {"thumbnailOffset": 1000}

    post_input: Dict[str, Any] = {
        "text": POST_TEXT,
        "channelId": channel_id,
        "schedulingType": "automatic",
        "mode": "shareNow",
        "assets": [{"video": video}],
    }
    metadata = service_metadata(service, filename)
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


def state_label(sent: Set[str]) -> str:
    if set(PLATFORMS).issubset(sent):
        return "published"
    return "sent:" + ",".join([p for p in PLATFORMS if p in sent])


def main() -> int:
    api_key = env("BUFFER_API_KEY", required=True)
    env("GITHUB_TOKEN", required=True)

    if set(PLATFORMS) != {"tiktok", "instagram", "youtube"}:
        raise RuntimeError("BUFFER_PLATFORMS must contain exactly: tiktok,instagram,youtube")

    queue = list_queue_assets(github_get_release())
    if not queue:
        print(f"QUEUE EMPTY: no unpublished video assets in release '{RELEASE_TAG}'", flush=True)
        return 0

    asset = queue[0]
    asset_id = int(asset["id"])
    filename = str(asset.get("name") or "video.mp4")
    video_url = str(asset.get("browser_download_url") or "").strip()
    if not video_url:
        raise RuntimeError("GitHub release asset has no browser_download_url.")

    sent = parse_sent_label(str(asset.get("label") or ""))
    print(f"VIDEO: {filename}", flush=True)
    print(f"CURRENT STATE: {str(asset.get('label') or 'queued')}", flush=True)

    channels = list_channels(api_key)
    resolved = {service: resolve_channel(channels, service) for service in PLATFORMS if service not in sent}

    for service in PLATFORMS:
        if service in sent:
            print(f"SKIP {service}: already sent", flush=True)
            continue
        try:
            print(f"PUBLISHING -> {service}", flush=True)
            post = create_buffer_video_post(api_key, resolved[service], service, video_url, filename)
            print(f"SUCCESS {service}: {post.get('id')}", flush=True)
            sent.add(service)
            label = state_label(sent)
            update_asset_label(asset_id, label)
            print(f"GITHUB STATE -> {label}", flush=True)
        except Exception as exc:
            print(f"FAILED {service}: {exc}", flush=True)
            print("JOB STOPPED. Successful platforms stay recorded in the GitHub asset label.", flush=True)
            return 1

    print("JOB SUCCESS ✅ TikTok + Instagram + YouTube", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
