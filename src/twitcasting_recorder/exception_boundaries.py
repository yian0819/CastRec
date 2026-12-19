"""Exception boundaries for the desktop event loop and background threads."""
import logging
import sys
import threading

from twitcasting_recorder.errors import Category, describe_error


def install_exception_boundaries(controller):
    """Keep useful traces in the redacted log and notify the desktop on failures."""
    previous_system = sys.excepthook
    previous_thread = threading.excepthook

    def report(exc_type, exc, traceback, operation):
        record = describe_error(exc, Category.INTERNAL, operation)
        logger = logging.getLogger("twitcasting_recorder")
        if logger.handlers:
            logger.error("%s operation=%s", record.code, operation,
                         exc_info=(exc_type, exc, traceback))
        controller.task_error.emit(operation, f"{record.code}: {record.details}")

    def system_hook(exc_type, exc, traceback):
        if issubclass(exc_type, (SystemExit, KeyboardInterrupt)):
            previous_system(exc_type, exc, traceback)
            return
        report(exc_type, exc, traceback, "gui_callback")

    def thread_hook(args):
        if issubclass(args.exc_type, (SystemExit, KeyboardInterrupt)):
            previous_thread(args)
            return
        report(args.exc_type, args.exc_value, args.exc_traceback, "background_thread")

    sys.excepthook = system_hook
    threading.excepthook = thread_hook

    def restore():
        sys.excepthook = previous_system
        threading.excepthook = previous_thread
    return restore
