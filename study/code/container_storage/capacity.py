"""Check the host export disk as well as the container's virtual filesystems."""

import shutil


RUNTIME_RESERVE = 10 * 2**30


def check(system, layout):
    if not layout.project.is_dir():
        raise RuntimeError("The host project mount is unavailable: " + str(layout.project))

    paths = [layout.project, layout.data / ("patients" if system == "prepare" else system)]

    if system != "prepare":
        paths.append(layout.results / system)

    for path in paths:
        existing = path

        while not existing.exists():
            if existing.parent == existing:
                raise RuntimeError("No accessible filesystem ancestor: " + str(existing))
            existing = existing.parent

        free = shutil.disk_usage(existing).free

        if free < RUNTIME_RESERVE:
            raise RuntimeError("Storage reserve reached at " + str(path) + ": "
                               + format(free / 2**30, ".1f") + " GiB free; at least 10 GiB is required. "
                               "Free space before repeating the study command. Saved measurements are retained.")
