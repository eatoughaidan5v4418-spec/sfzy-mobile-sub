from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/128.0.0.0 Safari/537.36"
)


class NetworkError(RuntimeError):
    """Raised when a required remote resource cannot be retrieved safely."""


def _normalise_proxy(value: str | None) -> str | None:
    if not value:
        return None
    value = value.strip()
    if not value:
        return None
    if ";" in value or "=" in value:
        entries: dict[str, str] = {}
        for item in value.split(";"):
            if "=" in item:
                key, item_value = item.split("=", 1)
                entries[key.strip().lower()] = item_value.strip()
        value = entries.get("https") or entries.get("http") or value
    if "://" not in value:
        value = f"http://{value}"
    return value


def _windows_proxy() -> str | None:
    if sys.platform != "win32":
        return None
    try:
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
            if not enabled:
                return None
            server, _ = winreg.QueryValueEx(key, "ProxyServer")
            return _normalise_proxy(str(server))
    except (OSError, ValueError):
        return None


def resolve_proxy(explicit: str | None = "auto") -> str | None:
    """Resolve an HTTP proxy without ever logging embedded credentials."""

    if explicit and explicit.lower() == "none":
        return None
    if explicit and explicit.lower() != "auto":
        return _normalise_proxy(explicit)

    for name in ("SFZY_PROXY", "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        value = _normalise_proxy(os.environ.get(name))
        if value:
            return value
    return _windows_proxy()


class HttpClient:
    def __init__(self, proxy: str | None = "auto", timeout: float = 30.0) -> None:
        self.timeout = timeout
        self.proxy = resolve_proxy(proxy)
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": DEFAULT_USER_AGENT})
        if self.proxy:
            self.session.proxies.update({"http": self.proxy, "https": self.proxy})

        retry = Retry(
            total=4,
            connect=4,
            read=4,
            status=4,
            backoff_factor=0.8,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=frozenset(("GET", "HEAD", "POST")),
            raise_on_status=False,
        )
        adapter = HTTPAdapter(max_retries=retry)
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)

    def close(self) -> None:
        self.session.close()

    def __enter__(self) -> "HttpClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def get(self, url: str, **kwargs: Any) -> requests.Response:
        timeout = kwargs.pop("timeout", self.timeout)
        try:
            response = self.session.get(url, timeout=timeout, **kwargs)
            response.raise_for_status()
            return response
        except requests.RequestException as exc:
            raise NetworkError(f"GET request failed for {safe_origin(url)}: {exc}") from exc

    def post_json(self, url: str, payload: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        timeout = kwargs.pop("timeout", self.timeout)
        try:
            response = self.session.post(url, json=payload, timeout=timeout, **kwargs)
            response.raise_for_status()
            data = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise NetworkError(f"JSON POST failed for {safe_origin(url)}: {exc}") from exc
        if not isinstance(data, dict):
            raise NetworkError(f"Unexpected JSON response from {safe_origin(url)}")
        return data

    def get_text(self, url: str, **kwargs: Any) -> str:
        response = self.get(url, **kwargs)
        try:
            return response.content.decode("utf-8-sig")
        except UnicodeDecodeError:
            return response.text

    def download(
        self,
        url: str,
        destination: Path,
        *,
        max_bytes: int,
        timeout: float = 120.0,
        headers: dict[str, str] | None = None,
    ) -> int:
        destination.parent.mkdir(parents=True, exist_ok=True)
        response = self.get(url, stream=True, timeout=timeout, headers=headers or {})
        announced = response.headers.get("content-length")
        if announced and int(announced) > max_bytes:
            raise NetworkError(
                f"Remote file from {safe_origin(url)} exceeds the {max_bytes} byte limit"
            )

        total = 0
        try:
            with destination.open("wb") as handle:
                for chunk in response.iter_content(chunk_size=1024 * 256):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > max_bytes:
                        raise NetworkError(
                            f"Downloaded file from {safe_origin(url)} exceeded the safety limit"
                        )
                    handle.write(chunk)
        except Exception:
            destination.unlink(missing_ok=True)
            raise
        return total


def safe_origin(url: str) -> str:
    """Return only the scheme and host so logs never leak query tokens."""

    try:
        from urllib.parse import urlsplit

        parts = urlsplit(url)
        return f"{parts.scheme}://{parts.netloc}"
    except ValueError:
        return "remote endpoint"
