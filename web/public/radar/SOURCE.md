# Radar assets (2D replay + Map Zones)

**Source:** [MurkyYT/cs2-map-icons](https://github.com/MurkyYT/cs2-map-icons) at commit
`e4084ea21b0093603e984d53f255a66851dbf9e2` (2026-11-20, manifest `8225060435969537482`).

- `images/radars/<map>_radar_psd.png` → `web/public/radar/<map>.png`
- `images/radars/<map>_lower_radar_psd.png` → `web/public/radar/<map>_lower.png` (Nuke, Train, Vertigo)
- `data/radar_info/<map>.txt` → `docs/cs2-radars/<map>.txt` (the game's `resource/overviews/<map>.txt`:
  `pos_x`, `pos_y`, `scale`, `verticalsections`, spawn / bombsite positions)

Images and coordinates come from **one build**: the radar texture and the overview values that
describe it are downloaded from the same commit, and `docs/cs2-radars/manifest.json` pins the commit
plus the sha256 of every file (`python scripts/fetch_radars.py --check`).

**Native resolution, not upscaled:** the PNGs are copied byte for byte (1024×1024 for most maps,
2048×2048 for `de_debris`). `scripts/replay_maps.py` stores the effective `scale` (world units per
image pixel) and every screen position is derived from it, so markers, utility and the Map Zones
polygons share one projection.

**Credit:** the radar textures are Valve's own game assets (extracted from the Counter-Strike 2
depot by the repository above) — © Valve Corporation. `cs_italy`, `cs_office`, `de_ancient`,
`de_anubis`, `de_cache`, `de_cbble`, `de_dust2`, `de_inferno`, `de_mirage`, `de_nuke`, `de_overpass`,
`de_train` and `de_vertigo` are the in-game overhead maps. `de_debris`, `de_eldorado` and
`de_poseidon` are community **RadGen** renders (the game ships no radar for them) — same repository,
same commit.

**Rebuild:** `python scripts/fetch_radars.py` (network, pinned commit) then
`python scripts/replay_maps.py` (writes `web/public/radar/maps.json`). Tests:
`tests/server/test_replay_maps.py` (projection + real demo spawn / site anchors per map) and
`web/src/lib/replay-map.test.ts`.

**Mesh drawings are gone.** The former fallback (`scripts/build_radar.py`, awpy collision-mesh PNGs
served by the API) was deleted; every map the product lists has a real radar above. A map without a
radar entry renders an empty stage and the replay says so, instead of drawing geometry.
