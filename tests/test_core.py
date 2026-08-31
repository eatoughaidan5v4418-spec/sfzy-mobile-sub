from __future__ import annotations

import base64
import unittest
from datetime import datetime, timezone

import yaml

from sfzy_mobile.config import (
    AI_GROUP,
    AUTO_GROUP,
    FAILOVER_GROUP,
    MAIN_GROUP,
    load_and_validate_clash,
    make_mobile_clash,
    validate_v2ray,
)
from sfzy_mobile.ocr import _four_digit_candidates
from sfzy_mobile.youtube import parse_feed


class OcrCandidateTests(unittest.TestCase):
    def test_arabic_digits(self) -> None:
        self.assertEqual(_four_digit_candidates("今天的密码是1289"), ["1289"])

    def test_spaced_digits(self) -> None:
        self.assertEqual(_four_digit_candidates("口令 1 2 8 9"), ["1289"])

    def test_chinese_digits(self) -> None:
        self.assertEqual(_four_digit_candidates("今日暗号一二八九"), ["1289"])


class FeedTests(unittest.TestCase):
    def test_parse_feed(self) -> None:
        xml = """<?xml version="1.0" encoding="UTF-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom"
              xmlns:yt="http://www.youtube.com/xml/schemas/2015">
          <entry>
            <yt:videoId>abc123</yt:videoId>
            <title>免费节点更新</title>
            <published>2026-08-31T01:09:14+00:00</published>
          </entry>
        </feed>"""
        entries = parse_feed(xml)
        self.assertEqual(entries[0].video_id, "abc123")
        self.assertEqual(entries[0].title, "免费节点更新")


class ConfigTests(unittest.TestCase):
    @staticmethod
    def sample_config() -> dict:
        proxies = [
            {"name": "US-1", "type": "vless", "server": "one.example", "port": 443, "uuid": "1"},
            {"name": "JP-1", "type": "trojan", "server": "two.example", "port": 443, "password": "2"},
            {"name": "SG-1", "type": "vmess", "server": "three.example", "port": 443, "uuid": "3"},
        ]
        return {
            "mixed-port": 7890,
            "allow-lan": True,
            "external-controller": "0.0.0.0:9090",
            "proxies": proxies,
            "proxy-groups": [
                {"name": MAIN_GROUP, "type": "select", "proxies": [AUTO_GROUP, "US-1", "JP-1", "SG-1"]},
                {"name": AUTO_GROUP, "type": "url-test", "proxies": ["US-1", "JP-1", "SG-1"], "url": "http://example.com", "interval": 300},
            ],
            "rules": [f"MATCH,{MAIN_GROUP}"],
        }

    def test_mobile_transform_and_reparse(self) -> None:
        source = self.sample_config()
        source_bytes = yaml.safe_dump(source, allow_unicode=True, sort_keys=False).encode()
        parsed, summary = load_and_validate_clash(source_bytes)
        self.assertEqual(summary.node_count, 3)

        now = datetime(2026, 8, 31, tzinfo=timezone.utc)
        output, transformed_summary = make_mobile_clash(
            parsed,
            video_id="vJ3x0UiWR1s",
            video_published_at=now,
            generated_at=now,
        )
        data = yaml.safe_load(output.decode("utf-8"))
        names = {group["name"] for group in data["proxy-groups"]}
        self.assertTrue({MAIN_GROUP, AUTO_GROUP, FAILOVER_GROUP, AI_GROUP}.issubset(names))
        self.assertFalse(data["allow-lan"])
        self.assertEqual(data["external-controller"], "127.0.0.1:9090")
        self.assertEqual(transformed_summary.node_count, 3)

    def test_v2ray_base64_validation(self) -> None:
        raw = "vless://id@example.com:443#node\ntrojan://pw@example.com:443#node2"
        content = base64.b64encode(raw.encode("utf-8"))
        summary = validate_v2ray(content)
        self.assertEqual(summary.format, "base64-subscription")
        self.assertEqual(summary.link_count, 2)


if __name__ == "__main__":
    unittest.main()

