"""MedShift.

The version is read from pyproject.toml rather than repeated here, so there is
exactly one place to change it and no way for the two to drift apart. It is
shown in the interface: without a visible version, neither the user nor whoever
is helping them can answer "did the update actually land?".
"""

from __future__ import annotations

from pathlib import Path

_FALLBACK = "0.0.0"


def version() -> str:
    try:
        import tomllib  # stdlib on the 3.11+ the installer guarantees

        data = tomllib.loads(
            (Path(__file__).resolve().parent.parent / "pyproject.toml").read_text("utf-8")
        )
        return data["project"]["version"]
    except Exception:
        # A missing or unreadable pyproject must never stop the app starting.
        return _FALLBACK
