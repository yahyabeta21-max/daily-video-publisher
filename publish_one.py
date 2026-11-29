from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set

import requests


# ============================================================
# CONFIG
# ============================================================

BUFFER_API_URL = "https://api.buffer.com"
GITHUB_API_URL = "https://api.github.com"

GITHUB_REPO = "yahyabeta21-max/daily-video-publisher"

PLATFORMS = [
    p.strip().lower()
    for p in (
        os.getenv("BUFFER_PLATFORMS")
        or "tiktok,instagram,youtube"
    ).split(",")
    if p.strip()
]

RELEASE_TAG = (
    os.getenv("GITHUB_RELEASE_TAG")
    or "queue-v1"
).strip()

YOUTUBE_CATEGORY_ID = (
    os.getenv("YOUTUBE_CATEGORY_ID")
    or "24"
).strip()

YOUTUBE_PRIVACY = (
    os.getenv("YOUTUBE_PRIVACY")
    or "public"
).strip().lower()

YOUTUBE_MADE_FOR_KIDS = (
    os.getenv("YOUTUBE_MADE_FOR_KIDS")
    or "0"
).strip() == "1"


# ============================================================
# HASHTAGS
# ============================================================

INSTAGRAM_HASHTAGS = (
    "#Geography #WorldFacts #DidYouKnow "
    "#ViralReels #ExplorePage"
)

TIKTOK_HASHTAGS = (
    "#Geography #WorldFacts #MapTok #DidYouKnow "
    "#LearnOnTikTok #WorldMapTales #Fyp #ForYou #Viral"
)

YOUTUBE_HASHTAGS = (
    "#Shorts #Geography #WorldFacts #DidYouKnow "
    "#MapFacts #EducationalShorts #ViralShorts #WorldMapTales"
)


# ============================================================
# CHANNEL IDS
# ============================================================

ENV_CHANNEL_IDS = {
    "tiktok": "BUFFER_TIKTOK_CHANNEL_ID",
    "instagram": "BUFFER_INSTAGRAM_CHANNEL_ID",
    "youtube": "BUFFER_YOUTUBE_CHANNEL_ID",
}

VIDEO_EXTS = {
    ".mp4",
    ".mov",
    ".mpg",
    ".mpeg",
    ".avi",
    ".webm",
}


# ============================================================
# ENV
# ============================================================

def env(name: str, required: bool = False) -> str:
    value = (os.getenv(name) or "").strip()

    if required and not value:
        raise RuntimeError(
            f"Missing required environment variable: {name}"
        )

    return value


# ============================================================
# GITHUB
# ============================================================

def github_write_headers() -> Dict[str, str]:
    token = env("GITHUB_TOKEN", required=True)

    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def github_public_headers() -> Dict[str, str]:
    return {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "daily-video-publisher",
    }


def github_get_release() -> Dict[str, Any]:
    url = (
        f"{GITHUB_API_URL}/repos/"
        f"{GITHUB_REPO}/releases/tags/{RELEASE_TAG}"
    )

    print(
        f"GITHUB RELEASE URL: {url}",
        flush=True,
    )

    r = requests.get(
        url,
        headers=github_public_headers(),
        timeout=60,
    )

    if r.status_code != 200:
        raise RuntimeError(
            f"GitHub release lookup failed "
            f"({r.status_code}): "
            f"{r.text[:500]}"
        )

    data = r.json()

    print(
        f"GITHUB RELEASE FOUND: "
        f"{data.get('name')} / {data.get('tag_name')}",
        flush=True,
    )

    return data


def parse_sent_label(label: str) -> Set[str]:
    label = (label or "").strip().lower()

    if label == "published":
        return set(PLATFORMS)

    if not label.startswith("sent:"):
        return set()

    return {
        p.strip()
        for p in label[5:].split(",")
        if p.strip()
    }


def list_queue_assets(
    release: Dict[str, Any],
) -> List[Dict[str, Any]]:

    assets: List[Dict[str, Any]] = []

    for asset in release.get("assets") or []:

        name = str(
            asset.get("name")
            or ""
        )

        extension = Path(name).suffix.lower()

        if extension not in VIDEO_EXTS:
            continue

        label = str(
            asset.get("label")
            or ""
        ).strip().lower()

        if label == "published":
            continue

        assets.append(asset)

    # Oldest unpublished video first
    assets.sort(
        key=lambda a: (
            a.get("created_at") or "",
            a.get("id") or 0,
        )
    )

    return assets


def update_asset_label(
    asset_id: int,
    label: str,
) -> None:

    url = (
        f"{GITHUB_API_URL}/repos/"
        f"{GITHUB_REPO}/releases/assets/"
        f"{asset_id}"
    )

    r = requests.patch(
        url,
        headers=github_write_headers(),
        json={
            "label": label,
        },
        timeout=60,
    )

    if r.status_code != 200:
        raise RuntimeError(
            f"GitHub asset state update failed "
            f"({r.status_code}): "
            f"{r.text[:500]}"
        )


# ============================================================
# TITLE FROM FILE NAME
# ============================================================

def video_title_from_filename(filename: str) -> str:

    title = Path(filename).stem

    # --------------------------------------------------------
    # GitHub Releases may change:
    #
    # China Is Building a 4,500 KM Wall...
    #
    # into something like:
    #
    # China.Is.Building.a.4.500.KM.Wall...
    #
    # Here we restore it.
    # --------------------------------------------------------

    # Restore thousand separator:
    # 4.500 -> 4,500
    title = re.sub(
        r"(?<=\d)\.(?=\d{3}(?:\D|$))",
        ",",
        title,
    )

    # Remaining dots -> spaces
    title = title.replace(".", " ")

    # Underscores -> spaces
    title = title.replace("_", " ")

    # Remove accidental hashtags from filename
    title = re.sub(
        r"#\S+",
        "",
        title,
    )

    # Remove duplicated spaces
    title = re.sub(
        r"\s+",
        " ",
        title,
    ).strip()

    # Safety
    title = (
        title
        .replace("<", "")
        .replace(">", "")
    )

    return title or "Short video"


def youtube_title_from_filename(filename: str) -> str:
    title = video_title_from_filename(
        filename
    )

    return title[:100].rstrip()


# ============================================================
# TEXT PER PLATFORM
# ============================================================

def platform_text(
    service: str,
    filename: str,
) -> str:

    title = video_title_from_filename(
        filename
    )

    # Instagram:
    # TITLE + Instagram hashtags
    if service == "instagram":

        return (
            f"{title} "
            f"{INSTAGRAM_HASHTAGS}"
        )

    # TikTok:
    # TITLE + TikTok hashtags
    if service == "tiktok":

        return (
            f"{title} "
            f"{TIKTOK_HASHTAGS}"
        )

    # YouTube:
    # Description ONLY = hashtags
    if service == "youtube":

        return YOUTUBE_HASHTAGS

    return title


# ============================================================
# BUFFER GRAPHQL
# ============================================================

def buffer_graphql(
    api_key: str,
    query: str,
    variables: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:

    r = requests.post(
        BUFFER_API_URL,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json={
            "query": query,
            "variables": variables or {},
        },
        timeout=60,
    )

    try:
        data = r.json()

    except Exception:
        raise RuntimeError(
            f"Buffer returned non-JSON "
            f"({r.status_code}): "
            f"{r.text[:500]}"
        )

    if r.status_code != 200:
        raise RuntimeError(
            f"Buffer HTTP "
            f"{r.status_code}: "
            f"{data}"
        )

    if data.get("errors"):
        raise RuntimeError(
            f"Buffer GraphQL error: "
            f"{data['errors']}"
        )

    return data


# ============================================================
# BUFFER CHANNELS
# ============================================================

def list_channels(
    api_key: str,
) -> List[Dict[str, Any]]:

    org_query = """
    query GetOrganizations {
      account {
        organizations {
          id
          name
        }
      }
    }
    """

    org_data = buffer_graphql(
        api_key,
        org_query,
    )

    orgs = (
        (
            (org_data.get("data") or {})
            .get("account") or {}
        )
        .get("organizations") or []
    )

    channels: List[Dict[str, Any]] = []

    channels_query = """
    query GetChannels(
      $orgId: OrganizationId!
    ) {
      channels(
        input: {
          organizationId: $orgId
        }
      ) {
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

        data = buffer_graphql(
            api_key,
            channels_query,
            {
                "orgId": org_id,
            },
        )

        found = (
            (data.get("data") or {})
            .get("channels") or []
        )

        channels.extend(found)

    return channels


def resolve_channel(
    channels: Sequence[Dict[str, Any]],
    service: str,
) -> str:

    env_name = ENV_CHANNEL_IDS[
        service
    ]

    explicit = (
        os.getenv(env_name)
        or ""
    ).strip()

    if explicit:

        print(
            f"CHANNEL {service}: "
            f"using explicit ID "
            f"{explicit}",
            flush=True,
        )

        return explicit

    matches = [
        c
        for c in channels
        if (
            str(
                c.get("service")
                or ""
            ).lower()
            == service
        )
        and not c.get("isDisconnected")
        and not c.get("isLocked")
    ]

    if len(matches) == 1:

        channel = matches[0]

        print(
            f"CHANNEL {service}: "
            f"{channel.get('displayName') or channel.get('name')} "
            f"({channel.get('id')})",
            flush=True,
        )

        return str(
            channel["id"]
        )

    if not matches:

        raise RuntimeError(
            f"No active {service} "
            f"channel found in Buffer."
        )

    raise RuntimeError(
        f"Multiple active {service} "
        f"channels found. "
        f"Set {env_name} in CircleCI."
    )


# ============================================================
# PLATFORM METADATA
# ============================================================

def service_metadata(
    service: str,
    filename: str,
) -> Optional[Dict[str, Any]]:

    if service == "instagram":

        return {
            "instagram": {
                "type": "reel",
                "shouldShareToFeed": True,
            }
        }

    if service == "youtube":

        return {
            "youtube": {
                "type": "short",
                "title": youtube_title_from_filename(
                    filename
                ),
                "categoryId": YOUTUBE_CATEGORY_ID,
                "privacy": YOUTUBE_PRIVACY,
                "madeForKids": YOUTUBE_MADE_FOR_KIDS,
                "embeddable": True,
                "notifySubscribers": True,
            }
        }

    return None


# ============================================================
# CREATE BUFFER POST
# ============================================================

def create_buffer_video_post(
    api_key: str,
    channel_id: str,
    service: str,
    video_url: str,
    filename: str,
) -> Dict[str, Any]:

    mutation = """
    mutation CreateVideoPost(
      $input: CreatePostInput!
    ) {
      createPost(
        input: $input
      ) {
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

    video: Dict[str, Any] = {
        "url": video_url,
    }

    if service in {
        "instagram",
        "tiktok",
    }:

        video["metadata"] = {
            "thumbnailOffset": 1000,
        }

    post_input: Dict[str, Any] = {

        "text": platform_text(
            service,
            filename,
        ),

        "channelId": channel_id,

        "schedulingType": "automatic",

        "mode": "shareNow",

        "assets": [
            {
                "video": video,
            }
        ],
    }

    metadata = service_metadata(
        service,
        filename,
    )

    if metadata:
        post_input["metadata"] = (
            metadata
        )

    data = buffer_graphql(
        api_key,
        mutation,
        {
            "input": post_input,
        },
    )

    result = (
        (
            data.get("data")
            or {}
        )
        .get("createPost")
        or {}
    )

    if (
        result.get("message")
        and not result.get("post")
    ):

        raise RuntimeError(
            f"Buffer createPost failed "
            f"for {service}: "
            f"{result.get('message')}"
        )

    post = result.get(
        "post"
    )

    if not post:

        raise RuntimeError(
            f"Unexpected Buffer response "
            f"for {service}: "
            f"{data}"
        )

    return post


# ============================================================
# STATE
# ============================================================

def state_label(
    sent: Set[str],
) -> str:

    if set(
        PLATFORMS
    ).issubset(sent):

        return "published"

    ordered = [
        platform
        for platform in PLATFORMS
        if platform in sent
    ]

    return (
        "sent:"
        + ",".join(ordered)
    )


# ============================================================
# MAIN
# ============================================================

def main() -> int:

    buffer_api_key = env(
        "BUFFER_API_KEY",
        required=True,
    )

    env(
        "GITHUB_TOKEN",
        required=True,
    )

    expected_platforms = {
        "tiktok",
        "instagram",
        "youtube",
    }

    if set(
        PLATFORMS
    ) != expected_platforms:

        raise RuntimeError(
            "BUFFER_PLATFORMS must contain exactly: "
            "tiktok,instagram,youtube"
        )

    # ========================================================
    # GET RELEASE
    # ========================================================

    release = github_get_release()

    # ========================================================
    # GET QUEUE
    # ========================================================

    queue = list_queue_assets(
        release
    )

    if not queue:

        print(
            f"QUEUE EMPTY: "
            f"no unpublished video assets "
            f"in release '{RELEASE_TAG}'",
            flush=True,
        )

        return 0

    # ONE VIDEO PER RUN
    asset = queue[0]

    asset_id = int(
        asset["id"]
    )

    filename = str(
        asset.get("name")
        or "video.mp4"
    )

    video_url = str(
        asset.get(
            "browser_download_url"
        )
        or ""
    ).strip()

    if not video_url:

        raise RuntimeError(
            "GitHub Release Asset "
            "has no browser_download_url."
        )

    current_label = str(
        asset.get("label")
        or ""
    )

    already_sent = parse_sent_label(
        current_label
    )

    title = video_title_from_filename(
        filename
    )

    print(
        "=" * 70,
        flush=True,
    )

    print(
        f"VIDEO FILE: {filename}",
        flush=True,
    )

    print(
        f"CLEAN TITLE: {title}",
        flush=True,
    )

    print(
        f"ASSET ID: {asset_id}",
        flush=True,
    )

    print(
        f"CURRENT STATE: "
        f"{current_label or 'queued'}",
        flush=True,
    )

    print(
        "=" * 70,
        flush=True,
    )

    # ========================================================
    # SHOW FINAL TEXTS
    # ========================================================

    print(
        "\nINSTAGRAM:",
        flush=True,
    )

    print(
        platform_text(
            "instagram",
            filename,
        ),
        flush=True,
    )

    print(
        "\nTIKTOK:",
        flush=True,
    )

    print(
        platform_text(
            "tiktok",
            filename,
        ),
        flush=True,
    )

    print(
        "\nYOUTUBE TITLE:",
        flush=True,
    )

    print(
        youtube_title_from_filename(
            filename
        ),
        flush=True,
    )

    print(
        "\nYOUTUBE DESCRIPTION:",
        flush=True,
    )

    print(
        platform_text(
            "youtube",
            filename,
        ),
        flush=True,
    )

    print(
        "=" * 70,
        flush=True,
    )

    # ========================================================
    # BUFFER CHANNELS
    # ========================================================

    channels = list_channels(
        buffer_api_key
    )

    resolved: Dict[str, str] = {}

    for service in PLATFORMS:

        if service in already_sent:
            continue

        resolved[service] = (
            resolve_channel(
                channels,
                service,
            )
        )

    sent = set(
        already_sent
    )

    # ========================================================
    # PUBLISH
    # ========================================================

    for service in PLATFORMS:

        if service in sent:

            print(
                f"SKIP {service}: "
                f"already sent",
                flush=True,
            )

            continue

        print(
            f"\nPUBLISHING -> "
            f"{service}",
            flush=True,
        )

        try:

            post = create_buffer_video_post(
                api_key=buffer_api_key,
                channel_id=resolved[
                    service
                ],
                service=service,
                video_url=video_url,
                filename=filename,
            )

            print(
                f"SUCCESS {service}: "
                f"{post.get('id')}",
                flush=True,
            )

            sent.add(
                service
            )

            label = state_label(
                sent
            )

            update_asset_label(
                asset_id,
                label,
            )

            print(
                f"GITHUB STATE -> "
                f"{label}",
                flush=True,
            )

        except Exception as exc:

            print(
                f"FAILED {service}: "
                f"{exc}",
                flush=True,
            )

            print(
                "JOB STOPPED ❌",
                flush=True,
            )

            print(
                "Successful platforms "
                "are already saved "
                "in the GitHub asset label.",
                flush=True,
            )

            print(
                "Next retry will skip "
                "the platforms that "
                "already succeeded.",
                flush=True,
            )

            return 1

    # ========================================================
    # FINAL
    # ========================================================

    if expected_platforms.issubset(
        sent
    ):

        update_asset_label(
            asset_id,
            "published",
        )

        print(
            "\n"
            + "=" * 70,
            flush=True,
        )

        print(
            "JOB SUCCESS ✅",
            flush=True,
        )

        print(
            "TikTok ✅",
            flush=True,
        )

        print(
            "Instagram ✅",
            flush=True,
        )

        print(
            "YouTube ✅",
            flush=True,
        )

        print(
            "GITHUB STATE -> published",
            flush=True,
        )

        print(
            "=" * 70,
            flush=True,
        )

        return 0

    print(
        "JOB FAILED ❌ "
        "Incomplete platform state.",
        flush=True,
    )

    return 1


if __name__ == "__main__":
    raise SystemExit(
        main()
    )
