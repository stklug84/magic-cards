"""The paper collection, read from Moxfield: the generator's first inventory.

Moxfield's CSV export has no column for a card's binder, its location or its
notes. ``scripts/paper_collection.py`` reads the collection from the
signed-in collection page instead, through the installed Google Chrome.

Modules: ``moxfield`` (the site) and ``cli`` (the commands); the browser is
``mtgbrowser.chrome``, shared with the MTG Arena collection's tool.
Repository tooling only: the package is not part of the magic-cards-tools
wheel, and only the live commands need Playwright (``uv run`` installs it
from the script's inline metadata).
"""
