from __future__ import annotations

import base64
import copy
import hashlib
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import yaml


AUTO_GROUP = "♻️ 自动选择"
FAILOVER_GROUP = "🛟 故障转移"
AI_GROUP = "🤖 AI服务"
MAIN_GROUP = "🚀 节点选择"
MEDIA_GROUP = "🌍 国外媒体"
TEST_URL = "https://www.gstatic.com/generate_204"

SUPPORTED_SCHEMES = (
    "vmess://",
    "vless://",
    "trojan://",
    "ss://",
    "ssr://",
    "hysteria2://",
    "hy2://",
    "tuic://",
)

AI_RULES = (
    f"DOMAIN-SUFFIX,chatgpt.com,{AI_GROUP}",
    f"DOMAIN-SUFFIX,openai.com,{AI_GROUP}",
    f"DOMAIN-SUFFIX,oaistatic.com,{AI_GROUP}",
    f"DOMAIN-SUFFIX,oaiusercontent.com,{AI_GROUP}",
    f"DOMAIN-SUFFIX,anthropic.com,{AI_GROUP}",
    f"DOMAIN-SUFFIX,claude.ai,{AI_GROUP}",
    f"DOMAIN,gemini.google.com,{AI_GROUP}",
    f"DOMAIN-SUFFIX,perplexity.ai,{AI_GROUP}",
    f"DOMAIN-SUFFIX,poe.com,{AI_GROUP}",
)


class ConfigError(RuntimeError):
    """Raised when a downloaded subscription is not safe to publish."""


@dataclass(frozen=True)
class ClashSummary:
    node_count: int
    group_count: int
    rule_count: int
    protocol_counts: dict[str, int]


@dataclass(frozen=True)
class V2raySummary:
    format: str
    link_count: int
    scheme_counts: dict[str, int]


def sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _decode_text(content: bytes) -> str:
    if not content:
        raise ConfigError("Downloaded subscription is empty")
    if len(content) > 8 * 1024 * 1024:
        raise ConfigError("Downloaded subscription is unexpectedly large")
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ConfigError("Downloaded subscription is not UTF-8 text") from exc


def load_and_validate_clash(content: bytes) -> tuple[dict[str, Any], ClashSummary]:
    text = _decode_text(content)
    if "<html" in text[:1000].lower():
        raise ConfigError("Clash download returned an HTML page instead of YAML")
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ConfigError(f"Clash YAML could not be parsed: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError("Clash YAML root must be a mapping")

    proxies = data.get("proxies")
    groups = data.get("proxy-groups")
    rules = data.get("rules")
    if not isinstance(proxies, list) or not proxies:
        raise ConfigError("Clash YAML contains no proxy nodes")
    if not isinstance(groups, list) or not groups:
        raise ConfigError("Clash YAML contains no proxy groups")
    if not isinstance(rules, list) or not rules:
        raise ConfigError("Clash YAML contains no routing rules")

    names: list[str] = []
    protocols: Counter[str] = Counter()
    for index, proxy in enumerate(proxies):
        if not isinstance(proxy, dict):
            raise ConfigError(f"Proxy entry {index + 1} is not a mapping")
        name = str(proxy.get("name", "")).strip()
        protocol = str(proxy.get("type", "")).strip().lower()
        server = str(proxy.get("server", "")).strip()
        port = proxy.get("port")
        if not name or not protocol or not server or port in (None, ""):
            raise ConfigError(f"Proxy entry {index + 1} is missing a required field")
        names.append(name)
        protocols[protocol] += 1

    duplicates = [name for name, count in Counter(names).items() if count > 1]
    if duplicates:
        raise ConfigError(f"Clash YAML has {len(duplicates)} duplicate proxy names")
    if len(proxies) < 3:
        raise ConfigError("Clash YAML has too few nodes to replace the last known-good version")

    group_names = [str(group.get("name", "")) for group in groups if isinstance(group, dict)]
    if len(group_names) != len(set(group_names)):
        raise ConfigError("Clash YAML contains duplicate proxy-group names")

    return data, ClashSummary(
        node_count=len(proxies),
        group_count=len(groups),
        rule_count=len(rules),
        protocol_counts=dict(sorted(protocols.items())),
    )


def _deduplicate(items: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _find_group(groups: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    return next((group for group in groups if str(group.get("name")) == name), None)


def _upsert_group(
    groups: list[dict[str, Any]], name: str, replacement: dict[str, Any]
) -> dict[str, Any]:
    existing = _find_group(groups, name)
    if existing is None:
        groups.append(replacement)
        return replacement
    existing.clear()
    existing.update(replacement)
    return existing


def make_mobile_clash(
    source: dict[str, Any],
    *,
    video_id: str,
    video_published_at: datetime,
    generated_at: datetime,
) -> tuple[bytes, ClashSummary]:
    data = copy.deepcopy(source)
    proxies = data["proxies"]
    node_names = [str(proxy["name"]) for proxy in proxies]
    groups: list[dict[str, Any]] = data["proxy-groups"]

    data["allow-lan"] = False
    data["bind-address"] = "127.0.0.1"
    data["external-controller"] = "127.0.0.1:9090"
    data["mode"] = "rule"
    data["log-level"] = "warning"
    data["ipv6"] = False
    data["unified-delay"] = True
    data["tcp-concurrent"] = True
    data["global-client-fingerprint"] = "chrome"
    profile = data.setdefault("profile", {})
    if not isinstance(profile, dict):
        profile = {}
        data["profile"] = profile
    profile["store-selected"] = True
    profile["store-fake-ip"] = True

    _upsert_group(
        groups,
        AUTO_GROUP,
        {
            "name": AUTO_GROUP,
            "type": "url-test",
            "proxies": node_names,
            "url": TEST_URL,
            "interval": 300,
            "tolerance": 80,
            "lazy": True,
        },
    )
    _upsert_group(
        groups,
        FAILOVER_GROUP,
        {
            "name": FAILOVER_GROUP,
            "type": "fallback",
            "proxies": node_names,
            "url": TEST_URL,
            "interval": 300,
            "lazy": True,
        },
    )
    _upsert_group(
        groups,
        AI_GROUP,
        {
            "name": AI_GROUP,
            "type": "select",
            "proxies": [AUTO_GROUP, FAILOVER_GROUP, *node_names],
        },
    )

    main = _find_group(groups, MAIN_GROUP)
    if main is None:
        main = {"name": MAIN_GROUP, "type": "select", "proxies": []}
        groups.insert(0, main)
    current_main = [str(item) for item in main.get("proxies", [])]
    main["type"] = "select"
    main["proxies"] = _deduplicate([AUTO_GROUP, FAILOVER_GROUP, *current_main, *node_names])

    media = _find_group(groups, MEDIA_GROUP)
    if media is not None:
        media["proxies"] = _deduplicate(
            [AUTO_GROUP, FAILOVER_GROUP, *[str(item) for item in media.get("proxies", [])]]
        )

    # The upstream file occasionally leaves a handful of names from yesterday's
    # node list in every policy group. Mihomo rejects the whole profile when even
    # one reference is stale, so remove invalid references after all new groups
    # have been created.
    all_group_names = {str(group.get("name")) for group in groups if isinstance(group, dict)}
    allowed_literals = {"DIRECT", "REJECT", "REJECT-DROP", "PASS", "COMPATIBLE"}
    allowed_references = set(node_names) | all_group_names | allowed_literals
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("proxies"), list):
            continue
        group_name = str(group.get("name", ""))
        cleaned = [
            str(reference)
            for reference in group["proxies"]
            if str(reference) in allowed_references and str(reference) != group_name
        ]
        group["proxies"] = _deduplicate(cleaned)
        if not group["proxies"]:
            raise ConfigError(f"Proxy group {group_name!r} became empty after stale-name cleanup")

    existing_rules = [str(rule) for rule in data["rules"]]
    data["rules"] = [*AI_RULES, *[rule for rule in existing_rules if rule not in AI_RULES]]

    yaml_text = yaml.safe_dump(
        data,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
        width=4096,
    )
    header = (
        "# 由 sfzy-mobile-sub 自动生成，请勿手工编辑\n"
        f"# 来源视频: https://www.youtube.com/watch?v={video_id}\n"
        f"# 视频发布时间(UTC): {video_published_at.isoformat()}\n"
        f"# 生成时间(UTC): {generated_at.isoformat()}\n"
        "# 手机客户端建议将远程配置更新间隔设为 360 分钟\n"
    )
    output = (header + yaml_text).encode("utf-8")
    reparsed, summary = load_and_validate_clash(output)
    required_groups = {MAIN_GROUP, AUTO_GROUP, FAILOVER_GROUP, AI_GROUP}
    output_group_names = {
        str(group.get("name")) for group in reparsed.get("proxy-groups", []) if isinstance(group, dict)
    }
    if not required_groups.issubset(output_group_names):
        raise ConfigError("Generated mobile Clash config is missing required policy groups")
    output_node_names = {str(proxy.get("name")) for proxy in reparsed.get("proxies", [])}
    output_allowed = output_group_names | output_node_names | allowed_literals
    for group in reparsed.get("proxy-groups", []):
        invalid = [
            str(reference)
            for reference in group.get("proxies", [])
            if str(reference) not in output_allowed
        ]
        if invalid:
            raise ConfigError(
                f"Generated group {group.get('name')!r} still references {len(invalid)} missing nodes"
            )
    return output, summary


def _scheme_counts(text: str) -> Counter[str]:
    counts: Counter[str] = Counter()
    for scheme in SUPPORTED_SCHEMES:
        count = len(re.findall(rf"(?<![A-Za-z0-9+.-]){re.escape(scheme)}", text))
        if count:
            counts[scheme] = count
    return counts


def validate_v2ray(content: bytes) -> V2raySummary:
    text = _decode_text(content).strip()
    direct = _scheme_counts(text)
    best_text = text
    output_format = "plain-links"
    best_counts = direct

    compact = "".join(text.split())
    if re.fullmatch(r"[A-Za-z0-9+/_=-]+", compact or ""):
        padded = compact + "=" * ((4 - len(compact) % 4) % 4)
        for decoder in (base64.b64decode, base64.urlsafe_b64decode):
            try:
                decoded = decoder(padded).decode("utf-8")
            except (ValueError, UnicodeDecodeError):
                continue
            counts = _scheme_counts(decoded)
            if sum(counts.values()) > sum(best_counts.values()):
                best_text = decoded
                best_counts = counts
                output_format = "base64-subscription"

    link_count = sum(best_counts.values())
    if link_count < 1:
        raise ConfigError("V2ray subscription contains no supported node links")
    return V2raySummary(
        format=output_format,
        link_count=link_count,
        scheme_counts=dict(sorted(best_counts.items())),
    )
