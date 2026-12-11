#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["playwright>=1.55.1,<2"]
# ///
"""Pull the paper collection from Moxfield into paper-collection.json.

The generator's first inventory, next to arena-collection.json: run this
before the pipeline whenever the paper collection changed. Moxfield's CSV
export leaves out a card's binder, location and notes; the collection page
has them. ``uv run`` installs Playwright from the metadata above; it attaches
to the installed Google Chrome and downloads no browser. See ``mtgpaper.cli``
for the commands:

    uv run scripts/paper_collection.py login           # once: sign in, then Cmd+Q
    uv run scripts/paper_collection.py probe           # signed in? the rows' fields
    uv run scripts/paper_collection.py pull --dry-run  # read, check, show changes
    uv run scripts/paper_collection.py pull            # write the snapshot
"""

from __future__ import annotations

import sys
from pathlib import Path

from mtgbrowser.script import isolate_from_ambient_pythonpath
from mtgpaper.cli import main

if __name__ == "__main__":
    isolate_from_ambient_pythonpath(Path(__file__).resolve())
    sys.exit(main())
