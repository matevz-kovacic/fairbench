"""Keep batch progress free of terminal input echo; retain signal handling."""

from contextlib import contextmanager
import sys


@contextmanager
def quiet_input(stream=None):
    stream = sys.stdin if stream is None else stream

    if not stream.isatty():
        yield

        return

    import termios

    descriptor = stream.fileno()
    original = termios.tcgetattr(descriptor)
    quiet = original.copy()
    quiet[3] &= ~(termios.ECHO | termios.ECHONL)
    failure = None

    try:
        termios.tcsetattr(descriptor, termios.TCSANOW, quiet)
        yield

    except BaseException as error:
        failure = error
        raise

    finally:
        try:
            termios.tcsetattr(descriptor, termios.TCSANOW, original)

        except termios.error as error:
            if failure is None:
                raise

            failure.add_note("Could not restore terminal input: " + str(error))
