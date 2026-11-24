"""Concurrent acquisition only; scientific processing retains its original order.

The HTTP owner enforces the shared file/host/disk limits, including across Docker
containers. Here workers acquire independent files; the caller alone publishes
the ordered result. Exceptions abort the stage rather than returning a partial
success. Each nested batch is bounded, and HTTP limits cap their combined I/O.
"""
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
import os


def workers():
    value = int(os.environ.get("FAIRBENCH_DOWNLOAD_FILES", "4"))
    if not 1 <= value <= 32:
        raise ValueError("FAIRBENCH_DOWNLOAD_FILES must be between 1 and 32")
    return value


def ordered(function, items):
    items = list(items)
    if len(items) < 2 or workers() == 1:
        return [function(item) for item in items]
    with ThreadPoolExecutor(max_workers=min(workers(), len(items))) as pool:
        # A context cannot be entered by two threads at once. Give each task its
        # own copy so HTTP progress observers survive the thread boundary.
        futures = [pool.submit(copy_context().run, function, item) for item in items]
        try:
            return [future.result() for future in futures]
        except BaseException:
            for future in futures:
                future.cancel()
            raise


def mapping(function, resources):
    keys = list(resources)
    return dict(zip(keys, ordered(function, [resources[key] for key in keys])))
