"""Give Linux streaming threads more CPU weight without real-time scheduling."""
from contextlib import contextmanager
import logging
import os
import sys

STREAM_NICE = -10


@contextmanager
def streaming_priority():
    """Consume and close the stream on the same thread that enters this scope.

    Linux nice values are per-thread. Children inherit the calling thread's
    value across fork/exec, so this also covers the capture bridge. Password
    verification runs outside this scope at the gateway's original priority.
    """
    changed = False
    if sys.platform == "linux":
        try:
            original = os.getpriority(os.PRIO_PROCESS, 0)
            if original > STREAM_NICE:
                os.setpriority(os.PRIO_PROCESS, 0, STREAM_NICE)
                changed = True
        except OSError as exc:
            logging.getLogger(__name__).warning("Cannot prioritize streaming: %s", exc)
    try:
        yield
    finally:
        if changed:
            os.setpriority(os.PRIO_PROCESS, 0, original)
