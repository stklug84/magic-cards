"""The paper collection, read from Moxfield: the generator's first inventory.

Moxfield's CSV export has no column for a card's binder, its location or its
notes. ``scripts/paper_collection.py`` reads the collection from the
signed-in collection page instead, through the installed Google Chrome, and
writes ``paper-collection.json`` (the input ``scripts/generate_individuals.py``
turns into card individuals and ``MagicCardCollection.ttl``). The rows
Moxfield locates on MTG Arena are its copy of the MTG Arena collection: the
tool compares them with the CSV the MTG Arena tool writes for Moxfield and
writes what Moxfield lacks as ``arena-collection.moxfield-missing.csv``.

Modules: ``moxfield`` (the site), ``render`` (the files and reports) and
``cli`` (the commands); the browser is ``mtgbrowser.chrome``, shared with the
MTG Arena collection's tool, whose CSV format and file helpers ``render``
uses. Repository tooling only: the package is not part of the
magic-cards-tools wheel, and only the live commands need Playwright
(``uv run`` installs it from the script's inline metadata).
"""
