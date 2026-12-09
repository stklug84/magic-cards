# SPARQL Query Catalog

Reusable SPARQL 1.1 queries for the **Magic Cards Ontology** (`MagicCardsOntology.ttl`) and any instance graph
that conforms to it. The reference dataset is the card collection in `sets/*.ttl` (aggregated by
`MagicCardIndividuals.ttl`) together with the inventory graphs `MagicCardCollection.ttl` (paper) and
`MagicArenaCollection.ttl` (MTG Arena) and one of the two synergy graphs: `MagicCardSynergies.ttl` relates the
paper collection's cards, `MagicArenaSynergies.ttl` the MTG Arena collection's. A deck is built from one collection,
so load the synergy graph of that collection, not both. Deck-scoped queries
operate on deck instance graphs, which are not part of this
repository — load your own alongside the dataset.

Every query is a standalone `.rq` file with:

- a header comment describing **what it does**, plus
- a `# PARAMETERS:` section identifying every parameter you can edit to retarget the query. Deck-scoped
  queries cover **all decks** by default and carry an optional, commented-out `VALUES ?deck { … }` filter you
  can uncomment to restrict them; other parameters (card, keyword, format, …) remain `VALUES`-based, so every
  query runs as-is.

See [`INDEX.md`](INDEX.md) for the full catalog.

## Directory layout

```text
queries/
├── README.md                      this file
├── INDEX.md                       catalog of all queries with use cases & parameters
├── 01_deck_inventory/             list / count / aggregate over a deck
├── 02_card_metadata/              attribute-driven lookups (artist, set, subtype, …)
├── 03_synergies/                  card-to-card relationships
├── 04_legality/                   per-format banned / legal / restricted
├── 05_sets_and_printings/         set composition and rarity views
├── 06_rulings/                    official ruling text and dates
├── 07_graph_patterns/             CONSTRUCT / DESCRIBE / ASK / property paths
├── 08_ontology_introspection/     "what's in the schema" queries (no parameters)
├── 09_compound/                   multi-criteria queries combining several axes
├── 10_collection/                 the collections: copies, finishes, platforms, binders, notes
└── 11_mechanic_synergies/         synergy lists per game mechanic (energy, tokens, …)
```

## Conventions

Every query starts with the same prefix. Deck-scoped queries cover all decks by default, project the deck's
label first, and carry a commented-out `VALUES ?deck` filter:

```sparql
PREFIX mc: <urn:stklug84:MagicCardsOntology:2026-02-27#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>

SELECT ?deckName ?cardName WHERE {
  # To restrict to specific deck(s), uncomment and edit:
  # VALUES ?deck { mc:SomeDeck }

  OPTIONAL { ?deck rdfs:label ?deckName }

  ?deck mc:hasCard ?c .
  ?c mc:cardName ?cardName .
}
ORDER BY ?deckName ?cardName
```

To restrict the query to one deck, uncomment and edit the `VALUES` line:

```sparql
VALUES ?deck { mc:SomeOtherDeck }
```

Restricting to multiple decks is fine too:

```sparql
VALUES ?deck { mc:DeckA mc:DeckB mc:DeckC }
```

Other parameters (card, keyword, format, …) remain active `VALUES` clauses that you edit in place.

The single `mc:` prefix covers everything; no `deck:` or default prefix is needed because deck individuals
live in the ontology namespace by import.

## Synergy traversal

Synergy queries (sections 03, 07 and 09) walk the directional synergy edges using **SPARQL 1.1 property paths**:

```sparql
?card ( mc:hasSynergyWith
      | ^mc:hasSynergyWith
      | mc:amplifies
      | ^mc:amplifies
      | mc:isAmplifiedBy
      | ^mc:isAmplifiedBy
      | mc:enables
      | ^mc:enables
      | mc:isEnabledBy
      | ^mc:isEnabledBy ) ?other .
```

This pattern means "any synergy edge in either direction." It does **not** require OWL reasoning, so it works
directly against an unmaterialized graph in any SPARQL 1.1 engine (rdflib, Apache Jena, GraphDB, Stardog,
Blazegraph, Virtuoso).

If you have OWL-RL closure available, the explicit `:isAmplifiedBy` / `:isEnabledBy` and reverse
`:hasSynergyWith` triples are already materialized as inverses, so a simpler `?card mc:hasSynergyWith ?other`
pattern is sufficient.

## Running the queries

Most SPARQL engines do **not** follow `owl:imports` automatically, so load the ontology, the per-set instance
files, the synergy graph of the collection you build from (the examples load the paper one;
use `MagicArenaSynergies.ttl` for MTG Arena), and any deck instance graphs of your own explicitly.

### rdflib (Python)

```python
from pathlib import Path
from rdflib import Graph

g = Graph()
for ttl in ["MagicCardsOntology.ttl", "MagicCardSynergies.ttl",
            "MagicCardCollection.ttl", "MagicArenaCollection.ttl",
            *Path("sets").glob("*.ttl")]:
    g.parse(ttl, format="turtle")

query = Path("queries/01_deck_inventory/01_list_all_decks.rq").read_text()
for row in g.query(query):
    print(row)
```

### Apache Jena `arq`

```bash
arq --data MagicCardsOntology.ttl \
    --data MagicCardSynergies.ttl \
    --data MagicCardCollection.ttl \
    --data MagicArenaCollection.ttl \
    $(printf -- '--data %s ' sets/*.ttl) \
    --query queries/01_deck_inventory/01_list_all_decks.rq
```

### GraphDB / Stardog / Blazegraph

Load all TTL files into a single repository / database, then paste the contents of any `.rq` file into the
Workbench SPARQL editor.

## Notes on the data model

A few patterns recur across queries:

- **Deck membership** is asserted directly: `?deck mc:hasCard ?c` (inverse
  `mc:isInDeck`). Copy counts are reified as `DeckEntry` individuals —
  `?deck mc:hasDeckEntry ?e . ?e mc:entryCard ?c ; mc:quantity ?n .` — and
  several queries (`01/02`, `01/03`, `01/05`, `01/08`, `07/06`) are written
  against them. Commander deck graphs typically assert one entry per unique
  card (quantity 1 except basic lands; total = 100).
- **Physical inventory** is reified analogously in
  `MagicCardCollection.ttl`: `mc:MagicCardCollection mc:hasCollectionEntry ?e .
  ?e mc:entryCard ?c ; mc:quantity ?n ; mc:hasFinish ?f ; mc:hasCondition ?cond .`
  One `CollectionEntry` is one collected *variant* — a distinct combination
  of printing, finish and condition — and its quantity is the total number of
  copies held in that variant. No two entries share a variant, but a printing
  owned in several finishes or conditions still has several entries, so
  aggregate per card with `SUM(?n)`. The graph models no valuation data.
  `DeckEntry` and `CollectionEntry` share the `mc:entryCard` / `mc:quantity`
  properties via their common superclass `mc:CardEntry` — restrict by class
  (`?e rdf:type mc:CollectionEntry`) or traverse from the container when the
  distinction matters. Every entry also names its collection:
  `?e mc:inCollection ?collection`. Nothing infers one direction from the
  other at query time, so a query traverses the one it needs explicitly.
- **Binders and placements** say where the copies of a paper entry are kept
  without splitting the entry. The collection lists its binders
  (`?collection mc:hasBinder ?b . ?b rdfs:label ?name`), and an entry lists
  its placements: `?e mc:hasPlacement ?p . ?p mc:placementQuantity ?k .`
  with an optional `mc:inBinder ?b` and an optional `mc:collectionNote ?note`
  (a placement has a binder, a note, or both). One placement is the copies of
  the entry that share a binder and a note; placements are blank nodes.
  Copies in no binder and without a note have **no** placement, so an entry's
  unplaced copies are `?n - SUM(?k)`, and an entry without placements must
  survive the join (`OPTIONAL` + `COALESCE(…, 0)`; see `10_collection/07`
  and `10_collection/09`).
- **The MTG Arena collection** is a second `Collection` in
  `MagicArenaCollection.ttl`: `mc:MTGArenaCollection mc:hasCollectionEntry ?e .
  ?e mc:entryCard ?c ; mc:quantity ?n .` Digital copies have no finish or
  condition, so it has exactly one entry per printing. Each collection names
  its platform: `?collection mc:isHeldOn mc:PaperMagic` (or `mc:MTGArena`), so
  a query over both groups by `?platform` (`10_collection/06`). A printing
  held in both collections is one card individual with an entry in each.
- **Colors and color identity**: cards assert both `mc:hasColor` and
  `mc:hasColorIdentity`, and colorless is never a value of either. A colorless
  card asserts no `mc:hasColor`; a card with a colorless color identity asserts
  no `mc:hasColorIdentity`. The two differ: Azorius Signet is colorless, but its
  color identity is white-blue. Commander deck checks (rule 903.5c) use
  `mc:hasColorIdentity`.
- **Basic lands** in deck graphs are distinct printing-specific Card individuals named
  `mc:ForestAetherdrift291`, `mc:IslandAetherdrift282`, `mc:MountainAetherdrift288` (from the
  `sets/Aetherdrift.ttl` set graph, set code `DFT`) — the bare `mc:Forest` / `mc:Island` / `mc:Mountain`
  IRIs are reserved for the basic-land *subtype* individuals in the main ontology.
- **Legality** is reified as a `LegalityMapping` per (card, format):
  `?card mc:hasLegality ?lm . ?lm mc:inFormat ?fmt ; mc:hasLegalityStatus ?status .`
- **Rulings** are reified as `Ruling` individuals with `mc:rulingDate` and `mc:rulingText`.
