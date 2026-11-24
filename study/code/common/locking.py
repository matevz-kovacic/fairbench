"""
Unit: common.locking
Layer: Adapter
Purpose: Serialize processes that publish into the same owned directory.
Contract: Advisory local-filesystem lock; released on exit or process death.
"""

import errno
import os
import time
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def exclusive(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    # Keep the inode after release: deleting it could split existing waiters
    # and new arrivals across different locks for the same resource.
    with path.open("a+b") as stream:
        _acquire(stream)

        try:
            yield

        finally:
            _release(stream)


def _acquire(stream):
    if os.name != "nt":
        import fcntl
        fcntl.flock(stream, fcntl.LOCK_EX)

        return

    import msvcrt

    while True:
        try:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)

            return

        except OSError as error:
            if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise

            time.sleep(0.1)


def _release(stream):
    if os.name != "nt":
        import fcntl
        fcntl.flock(stream, fcntl.LOCK_UN)

        return

    import msvcrt
    stream.seek(0)
    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
