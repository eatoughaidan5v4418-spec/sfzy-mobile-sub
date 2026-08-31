from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__
from .config import (
    ConfigError,
    load_and_validate_clash,
    make_mobile_clash,
    sha256_bytes,
    validate_v2ray,
)
from .network import HttpClient, NetworkError
from .ocr import OcrError, OcrResult, extract_daily_code
from .youtube import VideoEntry, download_video, find_latest_node_video


SFZY_API_URL = "https://sfzyapi.toolspile.com/"
DRIVE_DOWNLOAD_URL = "https://drive.google.com/uc?export=download&id={file_id}"


class PipelineError(RuntimeError):
    """Raised when the last-known-good output must be kept unchanged."""


@dataclass(frozen=True)
class UpdateResult:
    changed: bool
    video_id: str
    video_title: str
    updated_at: str | None
    clash_nodes: int | None
    v2ray_links: int | None
    message: str


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _atomic_write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _json_bytes(data: dict[str, Any]) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _outputs_are_present(output_dir: Path) -> bool:
    required = (output_dir / "clash.yaml", output_dir / "v2ray.txt", output_dir / "status.json")
    return all(path.is_file() and path.stat().st_size > 0 for path in required)


def _parse_worker_ids(data: dict[str, Any]) -> tuple[list[str], str]:
    if data.get("success") is not True:
        message = str(data.get("message") or "daily code was rejected")
        raise PipelineError(f"SFZY Worker rejected the OCR candidate: {message}")
    raw = str(data.get("data") or "")
    ids = [item.strip() for item in raw.split("|") if item.strip()]
    if len(ids) < 3 or any(not re.fullmatch(r"[A-Za-z0-9_-]{15,}", item) for item in ids[:3]):
        raise PipelineError("SFZY Worker returned an unexpected resource-ID list")
    return ids[:3], str(data.get("source") or "unknown")


def _download_drive_resource(client: HttpClient, file_id: str, path: Path, max_bytes: int) -> bytes:
    url = DRIVE_DOWNLOAD_URL.format(file_id=file_id)
    client.download(url, path, max_bytes=max_bytes, timeout=180)
    content = path.read_bytes()
    if content[:1000].lower().find(b"<html") >= 0:
        raise PipelineError("Google Drive returned an HTML confirmation page instead of the resource")
    return content


def run_update(
    *,
    output_dir: Path,
    state_path: Path,
    proxy: str | None = "auto",
    force: bool = False,
    max_video_age_hours: int = 120,
    code_override: str | None = None,
) -> UpdateResult:
    output_dir = output_dir.resolve()
    state_path = state_path.resolve()
    state = _read_json(state_path)

    try:
        with HttpClient(proxy=proxy) as client:
            video = find_latest_node_video(client, max_age_hours=max_video_age_hours)

            if (
                not force
                and state.get("video_id") == video.video_id
                and state.get("generator_version") == __version__
                and _outputs_are_present(output_dir)
            ):
                status = _read_json(output_dir / "status.json")
                return UpdateResult(
                    changed=False,
                    video_id=video.video_id,
                    video_title=video.title,
                    updated_at=status.get("updated_at"),
                    clash_nodes=(status.get("clash") or {}).get("node_count"),
                    v2ray_links=(status.get("v2ray") or {}).get("link_count"),
                    message="Latest video has already been published",
                )

            with tempfile.TemporaryDirectory(prefix="sfzy-mobile-") as temporary_dir:
                work = Path(temporary_dir)
                if code_override:
                    if not re.fullmatch(r"\d{4}", code_override):
                        raise PipelineError("Manual code override must contain exactly four digits")
                    ocr_result = OcrResult(
                        code=code_override,
                        timestamp_seconds=0,
                        context="manual authorised override",
                        confidence=1.0,
                        sampled_frames=0,
                        recognised_frames=0,
                    )
                    video_meta: dict[str, Any] = {"bytes": 0, "height": 0, "duration_seconds": 0}
                else:
                    video_path = work / "latest.mp4"
                    video_meta = download_video(client, video, video_path)
                    ocr_result = extract_daily_code(video_path)

                worker = client.post_json(
                    SFZY_API_URL,
                    {"pwd": ocr_result.code},
                    timeout=45,
                    headers={"Content-Type": "application/json"},
                )
                file_ids, worker_source = _parse_worker_ids(worker)

                v2ray_content = _download_drive_resource(
                    client, file_ids[0], work / "v2ray.txt", max_bytes=8 * 1024 * 1024
                )
                clash_source = _download_drive_resource(
                    client, file_ids[1], work / "clash.yaml", max_bytes=8 * 1024 * 1024
                )

                clash_data, source_clash_summary = load_and_validate_clash(clash_source)
                v2ray_summary = validate_v2ray(v2ray_content)
                now = _utc_now()
                mobile_clash, mobile_clash_summary = make_mobile_clash(
                    clash_data,
                    video_id=video.video_id,
                    video_published_at=video.published_at,
                    generated_at=now,
                )

                status = {
                    "ok": True,
                    "updated_at": now.isoformat(),
                    "generator_version": __version__,
                    "source": "SFZY public YouTube disclosure and resource Worker",
                    "video": {
                        "id": video.video_id,
                        "title": video.title,
                        "published_at": video.published_at.isoformat(),
                        "url": video.url,
                    },
                    "ocr": {
                        "timestamp_seconds": ocr_result.timestamp_seconds,
                        "confidence": ocr_result.confidence,
                        "sampled_frames": ocr_result.sampled_frames,
                        "recognised_frames": ocr_result.recognised_frames,
                    },
                    "clash": {
                        "node_count": mobile_clash_summary.node_count,
                        "group_count": mobile_clash_summary.group_count,
                        "rule_count": mobile_clash_summary.rule_count,
                        "protocol_counts": mobile_clash_summary.protocol_counts,
                        "sha256": sha256_bytes(mobile_clash),
                        "source_sha256": sha256_bytes(clash_source),
                    },
                    "v2ray": {
                        "format": v2ray_summary.format,
                        "link_count": v2ray_summary.link_count,
                        "scheme_counts": v2ray_summary.scheme_counts,
                        "sha256": sha256_bytes(v2ray_content),
                    },
                    "worker_source": worker_source,
                    "video_download": video_meta,
                }
                new_state = {
                    "video_id": video.video_id,
                    "video_published_at": video.published_at.isoformat(),
                    "updated_at": now.isoformat(),
                    "generator_version": __version__,
                    "clash_sha256": status["clash"]["sha256"],
                    "v2ray_sha256": status["v2ray"]["sha256"],
                }

                # All remote content has been validated before any last-known-good file is replaced.
                _atomic_write(output_dir / "clash.yaml", mobile_clash)
                _atomic_write(output_dir / "v2ray.txt", v2ray_content)
                _atomic_write(output_dir / "status.json", _json_bytes(status))
                _atomic_write(state_path, _json_bytes(new_state))

                return UpdateResult(
                    changed=True,
                    video_id=video.video_id,
                    video_title=video.title,
                    updated_at=now.isoformat(),
                    clash_nodes=mobile_clash_summary.node_count,
                    v2ray_links=v2ray_summary.link_count,
                    message=(
                        f"Published validated subscriptions; OCR code found at "
                        f"{ocr_result.timestamp_seconds:.2f}s"
                    ),
                )
    except (NetworkError, OcrError, ConfigError, OSError, ValueError) as exc:
        raise PipelineError(str(exc)) from exc

