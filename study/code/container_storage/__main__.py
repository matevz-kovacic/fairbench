"""Docker entrypoint for managed study storage."""

from .cli import main


if __name__ == "__main__":
    raise SystemExit(main())
