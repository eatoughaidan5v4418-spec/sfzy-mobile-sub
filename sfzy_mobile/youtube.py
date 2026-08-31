from __future__ import annotations

import html
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .network import HttpClient, NetworkError


CHANNEL_ID = "UCOQ5AdvDNOfyEAJY5SDXVZg"
CHANNEL_HANDLE = "SFZY666"
RSS_URL = "https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
WATCH_URL = "https://www.youtube.com/watch?v={video_id}"


@dataclass(frozen=True)
class VideoEntry:
    video_id: str
    title: str
    published_at: datetime

    @property
    def url(self) -> str:
        return WATCH_URL.format(video_id=self.video_id)


def _parse_datetime(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def parse_feed(xml_text: str) -> list[VideoEntry]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise NetworkError(f"YouTube channel feed is not valid XML: {exc}") from exc

    atom = "{http://www.w3.org/2005/Atom}"
    yt = "{http://www.youtube.com/xml/schemas/2015}"
    entries: list[VideoEntry] = []
    for node in root.findall(f"{atom}entry"):
        video_id = node.findtext(f"{yt}videoId", default="").strip()
        title = node.findtext(f"{atom}title", default="").strip()
        published = node.findtext(f"{atom}published", default="").strip()
        if not video_id or not title or not published:
            continue
        entries.append(VideoEntry(video_id, title, _parse_datetime(published)))
    return sorted(entries, key=lambda item: item.published_at, reverse=True)


def find_latest_node_video(
    client: HttpClient,
    *,
    channel_id: str = CHANNEL_ID,
    max_age_hours: int = 120,
) -> VideoEntry:
    feed = client.get_text(RSS_URL.format(channel_id=channel_id), timeout=30)
    entries = parse_feed(feed)
    keywords = ("节点", "v2ray", "clash", "免费节点更新")
    candidates = [entry for entry in entries if any(k in entry.title.lower() for k in keywords)]
    if not candidates:
        raise NetworkError("No recent node-update video was found in the channel feed")

    latest = candidates[0]
    age = datetime.now(timezone.utc) - latest.published_at
    if age > timedelta(hours=max_age_hours):
        raise NetworkError(
            f"Latest node video is {age.total_seconds() / 3600:.1f} hours old; refusing stale input"
        )
    return latest


def _extract_innertube_key(watch_html: str) -> str:
    match = re.search(r'"INNERTUBE_API_KEY":"([^"]+)"', watch_html)
    if not match:
        raise NetworkError("YouTube player API key was not present in the watch page")
    return match.group(1)


def _select_video_format(player: dict[str, Any]) -> dict[str, Any]:
    status = player.get("playabilityStatus", {}).get("status")
    if status != "OK":
        reason = player.get("playabilityStatus", {}).get("reason", "unknown reason")
        raise NetworkError(f"YouTube video is not playable: {status} ({reason})")

    streaming = player.get("streamingData") or {}
    progressive = [item for item in streaming.get("formats", []) if item.get("url")]
    direct_video = [item for item in streaming.get("adaptiveFormats", []) if item.get("url")]

    mp4_progressive = [
        item
        for item in progressive
        if "video/mp4" in str(item.get("mimeType", "")) and item.get("height")
    ]
    if mp4_progressive:
        suitable = [item for item in mp4_progressive if int(item.get("height", 0)) >= 360]
        pool = suitable or mp4_progressive
        return min(pool, key=lambda item: (int(item.get("height", 0)), int(item.get("bitrate", 0))))

    video_only = [
        item
        for item in direct_video
        if str(item.get("mimeType", "")).startswith("video/") and item.get("height")
    ]
    if not video_only:
        raise NetworkError("YouTube returned no direct video stream suitable for OCR")
    suitable = [item for item in video_only if int(item.get("height", 0)) >= 360]
    pool = suitable or video_only
    return min(pool, key=lambda item: (int(item.get("height", 0)), int(item.get("bitrate", 0))))


def get_direct_video_format(client: HttpClient, video: VideoEntry) -> dict[str, Any]:
    watch_html = client.get_text(video.url, timeout=45)
    api_key = _extract_innertube_key(watch_html)
    endpoint = f"https://www.youtube.com/youtubei/v1/player?key={api_key}"
    payload = {
        "videoId": video.video_id,
        "context": {
            "client": {
                "clientName": "ANDROID",
                "clientVersion": "20.10.38",
                "androidSdkVersion": 30,
                "hl": "zh-CN",
                "gl": "US",
            }
        },
        "contentCheckOk": True,
        "racyCheckOk": True,
    }
    headers = {
        "User-Agent": "com.google.android.youtube/20.10.38 (Linux; U; Android 11) gzip"
    }
    player = client.post_json(endpoint, payload, timeout=45, headers=headers)
    return _select_video_format(player)


def download_video(client: HttpClient, video: VideoEntry, destination: Path) -> dict[str, Any]:
    selected = get_direct_video_format(client, video)
    direct_url = html.unescape(str(selected["url"]))
    size = client.download(
        direct_url,
        destination,
        max_bytes=100 * 1024 * 1024,
        timeout=180,
        headers={
            "User-Agent": "com.google.android.youtube/20.10.38 (Linux; U; Android 11) gzip"
        },
    )
    return {
        "bytes": size,
        "height": int(selected.get("height", 0)),
        "itag": int(selected.get("itag", 0)),
        "duration_seconds": round(float(selected.get("approxDurationMs", 0)) / 1000, 2),
    }

