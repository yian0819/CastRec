"""Shared frozen entry point. The console executable hosts private workers."""
import sys
from pathlib import Path


def main():
    if sys.argv[1:2] == ["--recording-worker"]:
        from twitcasting_recorder.streamlink_worker import main as worker
        return worker()
    if Path(sys.executable).stem.casefold() == "castreccli":
        if sys.argv[1:2] == ["diagnose-local"]:
            raise SystemExit("Local diagnostics are unavailable in the product build")
        from twitcasting_recorder.product import mark_running
        mark_running()
        from twitcasting_recorder.cli import main as cli
        return cli()
    from twitcasting_recorder.gui import main as gui
    return gui()


if __name__ == "__main__":
    raise SystemExit(main())
