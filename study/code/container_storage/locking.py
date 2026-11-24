"""Process-lifetime Linux locks: shared patient readers and exclusive owners."""

from contextlib import ExitStack, contextmanager


@contextmanager
def hold(directory, names, *, readers=()):
    import fcntl

    directory.mkdir(parents=True, exist_ok=True)

    with ExitStack() as stack:
        for name in sorted(set(names)):
            stream = stack.enter_context((directory / (name + ".lock")).open("a+b"))
            mode = fcntl.LOCK_SH if name in readers else fcntl.LOCK_EX

            try:
                fcntl.flock(stream, mode | fcntl.LOCK_NB)

            except BlockingIOError as error:
                raise RuntimeError("Storage is in use by another preparation, study or reset: " + name) from error

        yield
