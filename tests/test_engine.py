import io
import threading
from pathlib import Path

import pytest

from twitcasting_recorder.engine import EngineError, InsufficientDiskSpaceError, StreamlinkEngine, TsPacketWriter


def packet(pid_byte):
    return bytes([0x47]) + bytes([pid_byte]) * 187


def test_ts_writer_buffers_arbitrary_chunks_and_discards_incomplete_tail():
    output = io.BytesIO()
    writer = TsPacketWriter(output)
    content = packet(0x10) + packet(0x20) + b"trailer"

    writer.write(content[:223])
    writer.write(content[223:])

    assert output.getvalue() == packet(0x10) + packet(0x20)
    assert writer.bytes_written == 376
    assert writer.trailing_bytes == len(b"trailer")


def test_ts_writer_rejects_non_transport_stream_bytes():
    writer = TsPacketWriter(io.BytesIO())

    with pytest.raises(EngineError, match="not aligned MPEG-TS"):
        writer.write(b"x" * 188)


def test_stream_selection_only_uses_offered_names():
    offered = {"low": object(), "high": object()}

    assert StreamlinkEngine.choose_stream(offered, ("high", "low")) == "high"
    with pytest.raises(EngineError, match="currently offered"):
        StreamlinkEngine.choose_stream(offered, ("unlisted",))
    with pytest.raises(EngineError, match="configure an offered stream name"):
        StreamlinkEngine.choose_stream(offered, ())
    assert StreamlinkEngine.choose_stream({"single": object()}, ()) == "single"


def test_twitcasting_prefers_transport_hls_over_websocket_best():
    websocket = object()
    streams = {"hls_low": object(), "hls_high": object(), "ws_main": websocket,
               "best": websocket, "worst": object()}
    assert StreamlinkEngine.choose_stream(streams, ("best",)) == "hls_high"
    assert StreamlinkEngine.choose_stream(streams, ("worst",)) == "hls_low"
    assert StreamlinkEngine.choose_stream(streams, ("720p",)) == "hls_high"
    with pytest.raises(EngineError):
        StreamlinkEngine.choose_stream({"ws_main": websocket, "best": websocket}, ("best",))


def test_worker_diagnostics_do_not_include_exception_message():
    from twitcasting_recorder.streamlink_worker import diagnostic_fields

    try:
        try:
            raise ValueError("https://example.invalid/?token=private")
        except ValueError as cause:
            error = EngineError("recording failed")
            error.stage = "first_packet"
            raise error from cause
    except EngineError as error:
        details = diagnostic_fields(error)
    assert details == {"stage": "first_packet", "exception_type": "ValueError"}
    assert "private" not in str(details)


class FakeReader:
    def __init__(self):
        self.closed = False

    def read(self, size):
        if not hasattr(self, "sent"):
            self.sent = True
            return packet(0x11)
        return b""

    def close(self):
        self.closed = True


class FakeStream:
    def __init__(self, reader):
        self.reader = reader

    def open(self):
        return self.reader


class FakeSession:
    def __init__(self, streams):
        self._streams = streams

    def streams(self, url):
        return self._streams


def test_engine_refuses_existing_output_and_preserves_original(tmp_path):
    existing = tmp_path / "recording.ts"
    existing.write_bytes(b"do not replace")
    reader = FakeReader()
    engine = StreamlinkEngine(session_factory=lambda: FakeSession({"low": FakeStream(reader)}))

    with pytest.raises(EngineError, match="FileExistsError"):
        engine.record_to_file("hls://local", ("low",), existing, threading.Event())

    assert existing.read_bytes() == b"do not replace"
    assert reader.closed is True


def test_engine_records_selected_complete_ts_packets(tmp_path):
    target = tmp_path / "recording.ts"
    reader = FakeReader()
    engine = StreamlinkEngine(session_factory=lambda: FakeSession({"low": FakeStream(reader)}))
    started = []

    result = engine.record_to_file("hls://local", ("low",), target, threading.Event(),
                                   on_recording=lambda: started.append(True))

    assert started == [True]
    assert target.read_bytes() == packet(0x11)
    assert result.bytes_written == 188
    assert result.trailing_bytes_discarded == 0
    assert reader.closed is True


def test_engine_reports_streamlink_start_failure_without_creating_file(tmp_path):
    target = tmp_path / "recording.ts"

    class FailingSession:
        def streams(self, url):
            raise ConnectionError("synthetic connection failure")

    engine = StreamlinkEngine(session_factory=FailingSession)

    with pytest.raises(EngineError, match="ConnectionError"):
        engine.record_to_file("hls://local", ("live",), target, threading.Event())

    assert not target.exists()


def test_stop_requested_before_file_creation_does_not_leave_empty_output(tmp_path):
    target = tmp_path / "recording.ts"
    reader = FakeReader()
    engine = StreamlinkEngine(session_factory=lambda: FakeSession({"low": FakeStream(reader)}))
    stop = threading.Event()
    stop.set()

    result = engine.record_to_file("hls://local", ("low",), target, stop)

    assert result.bytes_written == 0
    assert not target.exists()
    assert reader.closed is True


def test_low_disk_stop_policy_fails_before_output_and_closes_reader(tmp_path):
    reader = FakeReader()
    usage = lambda path: type("Usage", (), {"free": 9})()
    engine = StreamlinkEngine(session_factory=lambda: FakeSession({"low": FakeStream(reader)}),
                              minimum_free_space_bytes=10, disk_usage=usage)

    with pytest.raises(InsufficientDiskSpaceError, match="below configured minimum"):
        engine.record_to_file("hls://local", ("low",), tmp_path / "recording.ts.part",
                              threading.Event())

    assert not (tmp_path / "recording.ts.part").exists()
    assert reader.closed


def test_writer_error_is_an_engine_failure_and_reader_is_closed(tmp_path, monkeypatch):
    reader = FakeReader()
    engine = StreamlinkEngine(session_factory=lambda: FakeSession({"low": FakeStream(reader)}))

    def fail_write(self, data):
        raise OSError("synthetic disk write failure")

    monkeypatch.setattr(TsPacketWriter, "write", fail_write)
    with pytest.raises(EngineError, match="OSError"):
        engine.record_to_file("hls://local", ("low",), tmp_path / "recording.ts.part",
                              threading.Event())

    assert reader.closed
    assert (tmp_path / "recording.ts.part").is_file()


@pytest.mark.parametrize("short_first", [False, True])
def test_stop_at_buffer_boundary_keeps_complete_packets(tmp_path, short_first):
    stop = threading.Event()
    source = io.BytesIO(packet(1) * 1000)

    class Reader(FakeReader):
        def read(self, size):
            if short_first and source.tell() == 0:
                return source.read(233)
            stop.set()
            return source.read(size)

    reader = Reader()
    engine = StreamlinkEngine(session_factory=lambda: FakeSession({"hls_high": FakeStream(reader)}))
    output = tmp_path / "stream.ts"
    result = engine.record_to_file("hls://local", ("best",), output, stop)
    assert source.tell() == result.bytes_written == output.stat().st_size
    assert result.trailing_bytes_discarded == 0 and reader.closed
