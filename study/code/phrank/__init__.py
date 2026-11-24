"""Expose the study coordinator and keep this package distinct from upstream Phrank.

An explicit package prevents an installed upstream package of the same name from
overriding this project's modules. The native engine uses a private import name.
"""

from .coordinator import initialize, run

__all__ = ["initialize", "run"]
