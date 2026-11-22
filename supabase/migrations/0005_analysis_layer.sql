-- 0005: the precomputed analysis layer
--
-- `pipeline/analysis.py` writes findings / team analysis / zone overlay once at parse into
-- `analysis/a{N}/` so the API reads them instead of rebuilding `MatchData` per request
-- (docs/design/backend.md §3). A bundle therefore has a fifth layer.
alter type artifact_layer add value if not exists 'analysis';
