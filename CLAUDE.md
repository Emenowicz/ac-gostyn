# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Generator for an Assetto Corsa track mod of Kartodrom Gostyń (a real 800 m kart track). Geometry is computed from
measured data (GUGiK orthophoto + terrain model, OpenStreetMap), never hand-modelled (only single buildings may be
Blender models, `assets/`). `README.md` is the user-facing
manual, in Polish; keep it in Polish when updating it. It documents every `features.json` key in detail; read it
before adding or changing a feature type.

## Commands

On Windows use `py` (or `python`) instead of `python3`. Python 3.9+, **stdlib only**; there are no `pip` dependencies
and none should be added (numpy is used only inside Blender's bundled Python, by `textures.py`).

```
py test_trackgen.py          # the only test: plain asserts on a synthetic circular track, no Blender, under a minute
py build.py validate         # geometry + validation -> build/mesh.json, build/preview.svg, build/ortho_overlay.svg
py build.py all              # validate + Blender headless FBX + KN5 + mod folder -> build/
py build.py install          # copy build/content/tracks/kartodrom_gostyn into the game ($AC_ROOT, else Steam default)
```

`py build.py ai-line <replay.acreplay>` turns the fastest lap of an AC replay into `data/ai_line.csv` (+
`data/ai_pit_lane.csv`); `mod` writes them as `ai/fast_lane.ai` / `ai/pit_lane.ai` (`ai_line.py`). Lap times, replays
and the load log of test drives are in the user's `OneDrive\Documents\Assetto Corsa\out|replay|logs`.

There is no test runner or linter; `test_trackgen.py` is a script, so run it whole. Blender is found via `$BLENDER`,
then `blender` on PATH, then the macOS bundle. `build.py fetch-ortho` (one-off, ~80 MB into `build/cache/`) gives
the terrain its photo texture; without it the build still works with flat colours. `build.py fetch-trees` (one-off,
~420 MB of CC0 Poly Haven models into `build/cache/polyhaven/`) lets the build render the tree sprites from real
models; without it they stay procedural. The game must be closed before `install`.

Data-fetching commands (`import-osm`, `fit`, `fetch-elevation`, `fit-kerbs`, `fetch-surroundings`, `fetch-buildings`) rewrite files in
`data/`; their downloads (orthophotos, the 2 m DTM / DSM grids) are cached in `build/cache/`. **Do not run
`fit --force` or `fit-kerbs`**: `fit.classify()` is tuned to an older GUGiK photo and on the current one widens
the track ~0.9 m and overwrites hand-set kerb widths. The painted white edge lines are the reference for the
asphalt edge; adjust `data/centerline.csv` by hand against them.

## Pipeline

```
data/*.csv, *.json -> trackgen.py -> build/mesh.json -> blender_build.py (in Blender) -> FBX + .blend + materials.json
                                                                                   \-> kn5.py -> <folder>.kn5
```

- `build.py`: CLI and orchestration. Fetches data (GUGiK WMS/NMT, OSM), calls `trackgen.build()` + `validate()`,
  writes previews and the mod folder (`models.ini`, `data/surfaces.ini` from `SURFACES`, `ui/`), launches Blender
  with `--python-exit-code 1` so script errors fail the build, then writes the KN5.
- `trackgen.py`: all geometry, pure stdlib, so it is testable without Blender. `build(cfg, pts, ground, features,
  photo, photo_near)` returns a dict of `objects` (name, material, verts, faces, uvs) and `empties` (AC spawn and
  timing points); `validate()` returns `(errors, warnings)`. Errors abort the build (length off by >5%, holes,
  self-intersecting edges, barrier on asphalt, >65534 verts per object...). Coordinates: x east, y north, z up, in
  metres, relative to `origin_lat_lon` in `track.json`.
- `blender_build.py`: runs inside Blender (`-- mesh.json out.fbx [preview.png]`). Builds objects and materials,
  generates textures via `textures.py`, exports FBX, saves `.blend`, renders `ui/preview.png`, and writes
  `build/fbx/<folder>.materials.json` (the shader/value/texture settings per material).
- `kn5.py`: writes the KN5 directly from `mesh.json` + `materials.json` + `build/fbx/texture/`, so ksEditor is no
  longer needed. Its format and axis conventions were reverse-engineered from a ksEditor-written file (see its
  docstring); AC is y-up with position `(x, z, -y)` and flipped v. Shader variable lists come from `persistence.py`.
- `persistence.py`: shader definitions and the ksEditor "Load Persistence" `.fbx.ini` (only for manual inspection in
  ksEditor now).
- `textures.py`: procedural, seamless textures + normal maps (numpy, fixed seeds, deterministic). Texel sizes are
  tied to the UV scales in `trackgen` (`UV_M` = 4 m, `ROAD_UV_M` = 8 m); atlas layouts too (`TYRE_V`, `TREE_VIEWS`).
- `assets/<name>.blend` + `model_bake.py`: hand-made buildings (`"model"` on a `buildings` entry). `build.load_models` bakes
  each into one mesh + texture (cached on the file's hash), `trackgen._place_model` puts it on the footprint's
  `sign_edge` as `BLDG_MODEL_<NAME>`. The .blend is the source: edit it, never generate over it. The track, terrain and
  physics stay computed.
- `tree_bake.py`: runs inside Blender (from `blender_build.py`): renders the downloaded tree models with Cycles into
  the tree atlas, cached as `build/cache/tree_atlas.png` (keyed on the file and the models). `mesh.json` carries the
  model paths (`tree_models`) and `cache`.
- `map.png` + `data/map.ini` (`build.write_map`) and the replay cameras `data/cameras.ini` (`build.write_cameras`, from
  `cameras` in `features.json`; lap positions run along `data/ai_line.csv`) are written by `build.py mod`, no Blender.
- `extension/ext_config.ini` in the mod folder (`build.py: EXT_CONFIG`) is CSP-only config: GrassFX on the photo
  terrain.
- `fit.py`: BMP orthophoto reader and the colour classifier / edge fitting used by `fit` and `fit-kerbs`.
- Surroundings: `build.py fetch-surroundings` turns GUGiK DSM − DTM into `data/surroundings.json` (coarse ground,
  trees, building footprints); `trackgen._surroundings` builds the `FAR_*` objects from it beyond the terrain extent
  (the terrain = the `ortho` photo's extent), joined to the terrain on its edge. Its buildings come from
  `build.fetch_buildings` (OSM outlines, roof shapes fitted to the surface model; also `build.py fetch-buildings`).
  The church, hill monument and silo dome are `landmarks` in `features.json` (`trackgen._landmarks`, `FAR_MARK_*`).
  Beyond the surroundings' edge `trackgen._horizon` adds invented fields and woods (`FAR_FIELDS`, `FAR_WOODS`).

Constants are shared across files: `kn5.py` imports `trackgen.SMOOTH_MATERIALS` (smooth vs flat shading also
decides the KN5 vertex count, see `trackgen.ac_vertex_count`); `textures.py` texel sizes must match trackgen's UVs;
material names in trackgen must exist in `blender_build.py` / `persistence.py`.

## AC conventions that the code depends on

- **Object name = physics.** A leading digit + surface name (`1ROAD`, `2ROAD`, `1PIT`, `1KERB`, `1APRON`, `2APRON`,
  `1GRASS`..`3GRASS`, `1WALL`, `2WALL`) maps to an entry in `surfaces.ini`. Visual-only objects have names without
  a digit (`TYRES_*`, `LINES_*`, `TREES`, `FENCE`, `STANDS`, `BLDG_*`...). Barrier collision is an invisible
  `1WALL` (`collider` material), separate from the visible tyre stacks.
- KN5 uses uint16 indices, so every object must stay under 65534 AC vertices (validation checks it). The tyre stacks
  are already split into `TYRES_*`, `_2`, `_3`... by `trackgen._chunks`; any new dense object needs the same.
- **`1ROAD` stays one quad across per centreline sample.** A dense grid (0.5 m cells, ~70k triangles, tried for
  asphalt bumps) made AC lose the asphalt for metres on the straights: the kart sank onto the terrain 5 cm below it
  (`GRASS`, with its sine bumps) and was thrown into the air. Check a replay with the kart's height above `1ROAD`
  (constant ~0.32 m on a good mesh) after any change to the road mesh.
  **Under test, not driven yet:** the code now builds a dense grid again, split into 8 smaller objects (`ROAD_NAMES`).
  If a replay shows the kart sinking or jumping, go back to one quad across; if not, rewrite this item.
- Empties: `AC_START_n`, `AC_PIT_n`, `AC_TIME_0_L/R`, `AC_HOTLAP_START_0`.
- `WALL` must never be defined in `SURFACES` (`build.py`): it is AC's built-in wall surface; defined there, `1WALL` /
  `2WALL` turn into ground (karts drive through tyre walls and up low ones). Surface grip was tuned by test drives on
  the GX270 kart (the track's rental karts are Honda GX270): see the comment above `SURFACES`.
- Material values (ksAmbient/ksDiffuse, magicMult, multipliers) are matched to Kunos tracks (magione, drift in the
  game's `content/tracks`), which are the reference when tuning looks or surface physics.

## Data

All track corrections go into `data/`, never into generated meshes: `centerline.csv` (`x,y,z,width` every 2 m,
closed loop), `features.json` (start line, grid, kerbs, barriers, extra asphalt, scenery; keep its layout - write it
with `build.write_features`), `elevation.csv` (2 m terrain grid), `surroundings.json` (generated, the land round the
terrain), `track.json` (parameters; `placeholder` lists provisional values, `sources` the data sources). After
a data change, run `build.py validate` and check `build/ortho_overlay.svg` (the model drawn over the orthophoto) in a
browser.

The author knows the track locally. Facts they gave are tagged "(project author)" in comments and commits. Ask them
about ambiguous features instead of inferring from the photo (e.g. colours on the April 2026 photo are washed out:
all tyre barriers are red/yellow unless traced as `"tyres": "black"`).

## Commits

The history uses a one-line summary of what changed on the track, then a body of `-` bullets saying where each
value came from (photo, measurement, project author).
