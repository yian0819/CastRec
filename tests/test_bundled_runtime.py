"""Packaged media tools must never fall back to PATH or user overrides."""
import hashlib
import json
import sys

from twitcasting_recorder import runtime


def test_frozen_uses_verified_bundled_tools_only(tmp_path, monkeypatch):
    media = tmp_path / "media"
    media.mkdir()
    data = b"test media executable"
    (media / "ffmpeg.exe").write_bytes(data)
    (media / "sha256.json").write_text(json.dumps({"ffmpeg": hashlib.sha256(data).hexdigest()}))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    monkeypatch.setattr(runtime.shutil, "which", lambda *a, **k: "unrelated.exe")
    runtime.configure_tools("other")
    assert runtime.media_executable("ffmpeg") == str(media / "ffmpeg.exe")
    assert runtime.media_executable("ffprobe") is None
    assert "reinstall" in runtime.bundled_media_error("ffprobe")


def test_frozen_rejects_damaged_tool(tmp_path, monkeypatch):
    media = tmp_path / "media"
    media.mkdir()
    (media / "ffprobe.exe").write_bytes(b"damaged")
    (media / "sha256.json").write_text(json.dumps({"ffprobe": "0" * 64}))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert runtime.media_executable("ffprobe") is None
    assert "damaged" in runtime.bundled_media_error("ffprobe")
