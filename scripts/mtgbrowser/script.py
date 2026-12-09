"""How a collection script starts and what it prints.

``scripts/arena_collection.py`` and ``scripts/paper_collection.py`` are
``uv run`` scripts: uv builds an environment with Playwright from the
script's inline metadata.  Both call ``isolate_from_ambient_pythonpath``
before anything else and write their output through ``say``.
"""

from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

#: set by the re-exec of isolate_from_ambient_pythonpath
ISOLATED_ENV = "_MTG_COLLECTION_ISOLATED"


def say(*lines: str) -> None:
    """Write *lines* to standard output, one per line, at once.

    Flushed, so that a script whose output is piped or logged says what it
    is doing while it does it: ``login`` waits for a window to be quit, and
    a pull reads for a minute.
    """
    sys.stdout.write("".join(f"{line}\n" for line in lines))
    sys.stdout.flush()


def isolate_from_ambient_pythonpath(script: Path) -> None:
    """Re-exec *script* with the PYTHON* variables ignored if PYTHONPATH is set.

    A global PYTHONPATH of Homebrew site-packages shadows the environment uv
    builds for the script.
    """
    if os.environ.get(ISOLATED_ENV) or not os.environ.get("PYTHONPATH"):
        return
    environment = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    environment[ISOLATED_ENV] = "1"
    argv = [sys.executable, "-E", str(script), *sys.argv[1:]]
    os.execve(sys.executable, argv, environment)  # noqa: S606 - re-runs this very script without PYTHONPATH  # nosec B606
