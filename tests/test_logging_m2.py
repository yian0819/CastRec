import logging
from logging.handlers import RotatingFileHandler

from twitcasting_recorder.logging_config import create_app_logger


def test_application_logger_reuses_one_bounded_rotating_handler(tmp_path):
    name = "test.m2.rotation." + str(tmp_path.name)
    first = create_app_logger(tmp_path / "data", name=name)
    second = create_app_logger(tmp_path / "other", name=name)

    assert first is second
    assert len(first.handlers) == 1
    handler = first.handlers[0]
    assert isinstance(handler, RotatingFileHandler)
    assert handler.maxBytes == 5_000_000
    assert handler.backupCount == 5

    first.info("rotation smoke")
    handler.flush()
    assert (tmp_path / "data" / "logs" / "recorder.log").is_file()
    handler.close()
    first.removeHandler(handler)
