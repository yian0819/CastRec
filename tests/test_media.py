import json
import subprocess

from twitcasting_recorder.media import validate_transport_stream


class Completed:
    returncode = 0

    def __init__(self, payload):
        self.stdout = json.dumps(payload)


def good_payload():
    return {"format": {"format_name": "mpegts", "duration": "2.0"},
            "streams": [{"codec_type": "video", "codec_name": "h264"}]}


def test_ffprobe_metadata_accepts_nonempty_mpegts_video(tmp_path):
    output = tmp_path / "recording.ts"
    output.write_bytes(b"nonempty")
    calls = []

    result = validate_transport_stream(output, ffprobe="ffprobe-test",
                                       runner=lambda args, **kwargs: calls.append(args) or Completed(good_payload()))

    assert result.valid is True
    assert result.format_name == "mpegts"
    assert result.duration_seconds == 2.0
    assert calls[0][0] == "ffprobe-test"
    assert str(output) in calls[0]


def test_ffprobe_rejection_is_not_marked_valid(tmp_path):
    output = tmp_path / "recording.ts"
    output.write_bytes(b"invalid")
    result = validate_transport_stream(output, ffprobe="ffprobe-test",
                                       runner=lambda *args, **kwargs: type("Failed", (), {
                                           "returncode": 1, "stderr": "bad media", "stdout": ""
                                       })())

    assert result.valid is False
    assert result.reason == "FFprobe rejected the recording"


def test_ffprobe_requires_transport_format_and_video(tmp_path):
    output = tmp_path / "recording.ts"
    output.write_bytes(b"nonempty")
    no_video = {"format": {"format_name": "mpegts", "duration": "2"},
                "streams": [{"codec_type": "audio"}]}

    result = validate_transport_stream(output, ffprobe="ffprobe-test",
                                       runner=lambda *args, **kwargs: Completed(no_video))

    assert result.valid is False
    assert "video" in result.reason


def test_ffprobe_timeout_is_reported(tmp_path):
    output = tmp_path / "recording.ts"
    output.write_bytes(b"nonempty")

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])

    result = validate_transport_stream(output, ffprobe="ffprobe-test", runner=timeout)

    assert result.valid is False
    assert result.reason == "FFprobe timed out"
