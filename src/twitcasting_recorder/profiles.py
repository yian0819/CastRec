"""Strict account input parsing and bounded, credential-free avatar caching."""
from __future__ import annotations

import hashlib
import ipaddress
import os
import socket
import tempfile
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit
from urllib.request import Request, build_opener

from twitcasting_recorder.api_client import _NoRedirect
from twitcasting_recorder.config import SCREEN_ID_PATTERN


def parse_identifier(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("Invalid account identifier")
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("Invalid account identifier")
    value = value.strip()
    if "://" in value:
        parsed = urlsplit(value)
        if (parsed.scheme.lower() != "https" or parsed.netloc.lower() not in
                ("twitcasting.tv", "www.twitcasting.tv") or parsed.query or parsed.fragment):
            raise ValueError("Invalid TwitCasting URL")
        parts = parsed.path.strip("/").split("/")
        if len(parts) != 1:
            raise ValueError("Expected a TwitCasting account URL")
        value = unquote(parts[0])
    if value.startswith("@"):
        value = value[1:]
    if not SCREEN_ID_PATTERN.fullmatch(value):
        raise ValueError("Invalid account identifier")
    return value


class AvatarCache:
    """Only HTTPS images from known image hosts; never attach API credentials."""
    MAX_BYTES = 1024 * 1024
    MAX_FILES = 128
    HOST_SUFFIXES = ("twitcasting.tv", "moi.st", "twimg.com")

    def __init__(self, data_dir: Path, *, opener=None):
        self.directory = data_dir / "cache" / "avatars"
        self.opener = opener or build_opener(_NoRedirect())

    @classmethod
    def safe_url(cls, url: str) -> bool:
        try:
            p = urlsplit(url)
            host = (p.hostname or "").lower()
            if (p.scheme != "https" or p.username or p.password or p.port not in (None, 443)
                    or not any(host == s or host.endswith("." + s) for s in cls.HOST_SUFFIXES)):
                return False
            addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            return bool(addresses) and all(ipaddress.ip_address(a[4][0]).is_global for a in addresses)
        except (ValueError, OSError):
            return False

    def load(self, url: str) -> bytes | None:
        from PySide6.QtGui import QImageReader
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice
        # Some API responses contain HTTP image URLs. Try the same host over TLS only.
        try:
            parsed = urlsplit(url)
            if parsed.scheme == "http" and parsed.port is None:
                url = urlunsplit(parsed._replace(scheme="https"))
        except ValueError:
            return None
        if not self.safe_url(url):
            return None
        path = self.directory / (hashlib.sha256(url.encode()).hexdigest() + ".img")
        def valid(data):
            if not data or len(data) > self.MAX_BYTES:
                return False
            buf = QBuffer()
            buf.setData(QByteArray(data))
            buf.open(QIODevice.OpenModeFlag.ReadOnly)
            reader = QImageReader(buf)
            size = reader.size()
            return (reader.format().data().lower() in (b"png", b"jpeg", b"jpg", b"webp", b"gif")
                    and 0 < size.width() <= 4096 and 0 < size.height() <= 4096
                    and not reader.read().isNull())
        try:
            if path.exists():
                with path.open("rb") as f:
                    data = f.read(self.MAX_BYTES + 1)
                return data if valid(data) else None
            with self.opener.open(Request(url, headers={"Accept": "image/*"}), timeout=8) as response:
                data = response.read(self.MAX_BYTES + 1)
            if not valid(data):
                return None
            self.directory.mkdir(parents=True, exist_ok=True)
            # Bound cache growth without deleting any existing files.
            if len(list(self.directory.glob("*.img"))) < self.MAX_FILES:
                fd, tmp = tempfile.mkstemp(dir=self.directory)
                try:
                    with os.fdopen(fd, "wb") as f:
                        f.write(data)
                    os.replace(tmp, path)
                finally:
                    if os.path.exists(tmp):
                        os.unlink(tmp)
            return data
        except (OSError, ValueError):
            return None
