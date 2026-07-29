# Search

Studio search combines lexical matching, fuzzy identity matching, and evaluated semantic
embeddings.

`GET /api/v1/search/v2` searches projects, media, transcripts, identities, appearances,
allow-listed metadata, current captions, and technical provenance. Query-bound cursors
prevent filters from being changed between pages.

Identity visibility follows the canonical identity scope: workspace, project,
restricted, or private. Restricted/private names are not disclosed to ordinary members.
Raw embeddings, private metadata fields, local paths, and query-retention material are
never returned.

Semantic indexing is explicit and provider-routed. Documents retain source keys,
content hashes, provider/evaluation lineage, and source update timestamps. Retrieval
excludes stale sources and incompatible provider releases.

Hybrid ranking exposes bounded keyword rank, semantic similarity, identity, and recency
signals. Feedback tokens are actor-bound, expiring, tamper-evident, and retain only a
keyed query digest.
