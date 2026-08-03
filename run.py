"""Start MedShift and open it in the browser.

The user double-clicks one icon. Everything below is invisible to them: a
local web server bound to loopback, and a browser window pointed at it.

    python run.py
"""

from __future__ import annotations

import os
import sys
import threading
import webbrowser
from pathlib import Path

# Work no matter where the launcher is invoked from — a desktop shortcut, a
# packaged build, or a terminal in some other directory.
APP_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(APP_DIR))

HOST = "127.0.0.1"
PORT = int(os.environ.get("MEDSHIFT_PORT", "8765"))


def _prepare_output() -> Path | None:
    """Give the process somewhere safe to write.

    Two traps, both of which crash the app before it ever serves a page:
    pythonw.exe — what the desktop shortcut runs so no console window appears —
    has no stdout at all, so a bare print() raises. And a normal Windows
    console is cp1252, which cannot encode a single Hebrew character.
    """
    if sys.stdout is None or sys.stderr is None:
        from app import store

        log_path = store.data_dir() / "medshift.log"
        handle = open(log_path, "a", encoding="utf-8", buffering=1)
        sys.stdout = handle
        sys.stderr = handle
        return log_path

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    return None


def main() -> None:
    log_path = _prepare_output()

    import uvicorn

    from app import store

    store.init()
    # English on the console: Windows terminals do not apply the bidirectional
    # algorithm, so Hebrew status lines come out visually reversed. The
    # application UI is Hebrew; these diagnostics are not.
    print(f"Data:  {store.data_dir()}")
    if log_path:
        print(f"Log:   {log_path}")
    print(f"MedShift running at http://{HOST}:{PORT}")

    if os.environ.get("MEDSHIFT_NO_BROWSER") != "1":
        threading.Timer(1.2, lambda: webbrowser.open(f"http://{HOST}:{PORT}")).start()

    uvicorn.run("app.api:app", host=HOST, port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
