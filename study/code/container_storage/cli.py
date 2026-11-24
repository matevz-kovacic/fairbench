"""Small Docker CLI; scientific arguments are forwarded to the existing launcher."""

import argparse
import sys

from . import coordinator
from .layout import Layout


def main(arguments=None):
    arguments = list(sys.argv[1:] if arguments is None else arguments)
    layout = Layout.configured()
    additional = () if layout.original else ("prepare",)

    if arguments and arguments[0] in (*layout.systems, *additional):
        return coordinator.run(arguments[0], arguments[1:], layout)

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("migrate", "export", "reset"))
    owners = layout.systems if layout.original else (*layout.systems, "patients")
    parser.add_argument("system", choices=(*owners, "all"), nargs="?")
    options = parser.parse_args(arguments)

    if options.action == "reset" and options.system is None:
        parser.error("reset requires an explicit system name or all")

    return coordinator.manage(options.action, options.system or "all", layout)
