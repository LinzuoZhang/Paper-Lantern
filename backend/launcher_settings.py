"""Network settings for the desktop launcher and its child processes."""

from contextlib import contextmanager
from dataclasses import asdict, dataclass
from ipaddress import IPv4Address
import json
import os
import tempfile
import urllib.request


def parse_ip(value, label):
    text = str(value).strip().lower()
    if text == "localhost":
        return "127.0.0.1"
    try:
        address = IPv4Address(text)
        if address.is_multicast or text == "255.255.255.255":
            raise ValueError
    except ValueError:
        raise ValueError(f"{label}应为有效的 IPv4 地址。") from None
    return str(address)


def parse_port(value, minimum, label):
    text = str(value).strip()
    if not text.isascii() or not text.isdigit() or len(text) > 5 or not minimum <= int(text) <= 65535:
        raise ValueError(f"{label}应为 {minimum} 至 65535 的整数。")
    return int(text)


@dataclass(frozen=True)
class LauncherSettings:
    host: str = "127.0.0.1"
    port: int = 8000
    proxy_enabled: bool = False
    proxy_host: str = "127.0.0.1"
    proxy_port: int = 7890

    @classmethod
    def parse(cls, host, port, proxy_enabled, proxy_host, proxy_port):
        host = parse_ip(host, "监听 IP")
        port = parse_port(port, 0, "服务端口")
        proxy_host = parse_ip(proxy_host, "代理 IP")
        proxy_port = parse_port(proxy_port, 1, "代理端口")
        if not IPv4Address(proxy_host).is_loopback:
            raise ValueError("本机代理请填写回环地址，例如 127.0.0.1。")
        if proxy_enabled and port == proxy_port and host in ("0.0.0.0", proxy_host):
            raise ValueError("代理和服务不能使用同一个地址和端口。")
        return cls(host, port, proxy_enabled is True, proxy_host, proxy_port)

    @property
    def browser_host(self):
        return "127.0.0.1" if self.host == "0.0.0.0" else self.host

    @property
    def local_only(self):
        return IPv4Address(self.host).is_loopback

    @classmethod
    def load(cls, path):
        try:
            values = json.loads(path.read_text(encoding="utf-8"))
            return cls.parse(**values)
        except (OSError, TypeError, ValueError):
            return cls()

    def save(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as f:
            json.dump(asdict(self), f, ensure_ascii=False, indent=2)
        try:
            os.replace(f.name, path)
        finally:
            if os.path.exists(f.name):
                os.unlink(f.name)


@contextmanager
def service_proxy(settings):
    """Override urllib and inherited worker settings only for the running service."""
    if not settings.proxy_enabled:
        yield
        return
    proxy = f"http://{settings.proxy_host}:{settings.proxy_port}"
    bypass = ["localhost", "127.0.0.1", "::1", "[::1]", settings.browser_host, settings.proxy_host]
    existing = os.environ.get("no_proxy") or os.environ.get("NO_PROXY", "")
    bypass.extend(item.strip() for item in existing.split(",") if item.strip() not in ("", "*"))
    overrides = {
        "http_proxy": proxy, "https_proxy": proxy, "no_proxy": ",".join(dict.fromkeys(bypass)),
        "PAPER_LANTERN_EXPLICIT_PROXY": "1",
    }
    previous = {key: os.environ.get(key) for key in overrides}
    try:
        os.environ.update(overrides)
        # urlopen caches its opener, including the proxy settings from its first call.
        urllib.request.install_opener(None)
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        urllib.request.install_opener(None)
