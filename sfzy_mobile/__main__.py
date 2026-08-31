from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from .network import HttpClient, resolve_proxy, safe_origin
from .pipeline import PipelineError, run_update
from .youtube import find_latest_node_video


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sfzy-mobile",
        description="Generate stable Clash/v2ray subscriptions from SFZY's public daily video.",
    )
    subcommands = parser.add_subparsers(dest="command", required=True)

    update = subcommands.add_parser("update", help="Run one atomic subscription update")
    update.add_argument("--output", type=Path, default=Path("public"))
    update.add_argument("--state", type=Path, default=Path("state/state.json"))
    update.add_argument("--proxy", default="auto", help="auto, none, or an HTTP proxy URL")
    update.add_argument("--force", action="store_true")
    update.add_argument("--max-video-age-hours", type=int, default=120)
    update.add_argument(
        "--code",
        help="Authorised one-time four-digit override; normal scheduled runs use video OCR",
    )

    doctor = subcommands.add_parser("doctor", help="Check channel access and show the latest video")
    doctor.add_argument("--proxy", default="auto")
    doctor.add_argument("--max-video-age-hours", type=int, default=120)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "doctor":
        proxy = resolve_proxy(args.proxy)
        try:
            with HttpClient(proxy=args.proxy) as client:
                video = find_latest_node_video(
                    client, max_age_hours=args.max_video_age_hours
                )
        except Exception as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        result = {
            "ok": True,
            "proxy_enabled": proxy is not None,
            "video_id": video.video_id,
            "title": video.title,
            "published_at": video.published_at.isoformat(),
            "url": video.url,
        }
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    try:
        result = run_update(
            output_dir=args.output,
            state_path=args.state,
            proxy=args.proxy,
            force=args.force,
            max_video_age_hours=args.max_video_age_hours,
            code_override=args.code,
        )
    except PipelineError as exc:
        print(f"ERROR: update failed; last-known-good subscriptions were kept: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(asdict(result), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

