"""What the two collection tools share: the browser and the script's start.

``scripts/arena_collection.py`` (package ``mtgarena``) reads the MTG Arena
collection from Untapped.gg, ``scripts/paper_collection.py`` (package
``mtgpaper``) the paper collection from Moxfield. Both drive the installed
Google Chrome on a profile of their own, and both are ``uv run`` scripts.

Modules: ``chrome`` (Chrome on a dedicated profile, attached over CDP) and
``script`` (the script's output and its start without an ambient
PYTHONPATH). Repository tooling only: the package is not part of the
magic-cards-tools wheel, and it imports Playwright only inside a live
session, so the offline tests run without it.
"""
