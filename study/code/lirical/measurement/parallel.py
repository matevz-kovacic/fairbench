"""Bound patient JVMs; commit results on the caller thread and drain on exit."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from threading import Event


def run(jobs, execute, consume, workers):
    """Execute(job, cancel) owns its child; consume(job, value, error) owns writes."""
    if type(workers) is not int or workers < 1:
        raise ValueError("Patient workers must be a positive integer")

    stop = Event()
    pending = {}
    remaining = iter(jobs)
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="lirical-patient")

    def submit():
        job = next(remaining, None)

        if job is not None:
            pending[pool.submit(execute, job, stop)] = job

    try:
        for _ in range(workers):
            submit()

        while pending:
            finished, _ = wait(pending, timeout=.25, return_when=FIRST_COMPLETED)

            for future in finished:
                job = pending.pop(future)

                try:
                    value = future.result()

                except Exception as error:
                    consume(job, None, error)

                else:
                    consume(job, value, None)

                submit()

    finally:
        stop.set()

        for future in pending:
            future.cancel()

        # Snapshot cleanup cannot begin while any native process still uses it.
        pool.shutdown(wait=True, cancel_futures=True)
