"""Owned scratch directories released on success, failure and interruption."""

import tempfile
from contextlib import contextmanager
from pathlib import Path

from common import files


@contextmanager
def workspace(parent, prefix):
    parent = Path(parent).resolve()
    parent.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix=prefix, dir=parent))
    failure = None

    try:
        yield directory

    except BaseException as error:
        failure = error
        raise

    finally:
        try:
            files.remove_tree(directory, root=parent)

        except Exception as error:
            if failure is None:
                raise

            failure.add_note("Could not release Phen2Disease workspace: " + str(error))
