"""Bound native batch workers; all scientific commits remain on the caller."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from threading import Event


# Frozen 24-core server profile: six independent native batches, each with
# the existing 8 GiB heap. This changes scheduling only; each case still runs
# through the same native scoring/decoding path. Recorded in provenance.
WORKERS = 6


def run(groups, execute, consume, workers):
    if type(workers) is not int or workers < 1:
        raise ValueError("Batch workers must be a positive integer")

    stop = Event()
    pending = {}
    remaining = iter(groups)
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="exomiser-batch")

    def submit():
        group = next(remaining, None)

        if group is not None:
            pending[pool.submit(execute, group, stop)] = group

    try:
        for _ in range(workers):
            submit()

        while pending:
            finished, _ = wait(pending, timeout=.25, return_when=FIRST_COMPLETED)

            for future in finished:
                group = pending.pop(future)

                try:
                    value = future.result()

                except Exception as error:
                    consume(group, None, error)

                else:
                    consume(group, value, None)

                submit()

    finally:
        stop.set()

        for future in pending:
            future.cancel()

        pool.shutdown(wait=True, cancel_futures=True)
