# Changelog

All notable changes to `layercut-dsl` will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.2] - 2026-12-04

### Documentation
- **Honest Performance Figures (`CHANGELOG.md`, `README.md`):** Corrected the v1.0.1 single-core Pillow speedup claim from an estimate (`~3–5x`) to the measured `~1.8x–1.9x` single-core improvement on 1080×1920 24fps renders.
- **Explicit `resvg` Backend Status (`README.md`, `SKILL.md`):** Clarified that vector SVG compilation (`--export-svg`) and `--backend pillow` are verified by automated tests and CI, while live `--backend resvg` rasterization is marked experimental until tested locally with an installed `resvg` binary.

## [1.0.1] - 2026-12-04

### Added
- **True YAML -> Vector SVG Compiler & Optional `resvg` Backend (`svg_compiler.py`, `render_layercut.py`):**
  - Added `--export-svg <frame.svg|dir/>` to compile any LayerCut storyboard directly into clean, standalone vector SVG with 2.5D parallax transforms.
  - Added `--backend pillow|resvg|auto` so users with `resvg` installed can rasterize directly from compiled SVG, while falling back seamlessly to Pillow when `resvg` is absent.
- **2.5D Animated Subject Layer (`actor_layer`):** Added procedural animated character silhouettes (`traveler`, `scholar`, `sailor`, `rider`, `crowd`) with gait/breathing motions (`walk_right`, `walk_left`, `stand_breathe`, `ride_right`, `none`) plus optional external transparent PNG `src` or `sprites` frame sequences.
- **Transparent Validator Reporting (`validate_dsl.py`):** When coordinate validation fails on a layer, non-geometric checks (`enter`/`exit`, `variant`, timing, missing assets) still run, and any skipped geometric checks are explicitly surfaced via `checks-skipped-due-to-coord-error` warnings and the JSON `skipped_checks` array.

### Performance
- **~1.8x–1.9x Faster Single-Core Full-HD Pillow Rendering (measured 51.0s->27.0s / 43.8s->24.0s on 96 frames @ 1080x1920) (`layercut_engine.py`, `render_layercut.py`):**
  - Switched internal compositing directly onto an `RGB` base canvas (eliminating full-frame RGBA allocations and final RGBA->RGB conversions).
  - Cropped every static world plate to its tight non-transparent bounding box (`getbbox()`) so parallax resampling scales and pastes only visible pixels, plus tight-cropped UI patch caching and per-scene cache eviction.
  - Upgraded multi-core rendering to scene-aligned byte-budgeted chunks (~38 MB/chunk).

### Fixed
- **Monument Composition & Detail (`layercut_engine.py`, `examples/`):** Upgraded procedural `temples` (6-tier silhouette, rim lighting, carved niches, grand staircase, tiered hillside terraces) and `pyramids` (layered dune contours) to remove flat bottom voids, and repositioned `caption_bar` in `reel_parallax_preview.yaml` and `nusantara_spice_route_30s.yaml` so captions never cover the temple silhouette.
- **Cross-Font CI Verification (`tests/test_layercut_dsl.py`):** Added explicit Ubuntu/CI `DejaVu` font validation tests alongside SVG, `resvg`, `actor_layer`, and validator skipped-check tests.

## [1.0.0] - 2026-12-04

### Added
- **Zero-Dependency YAML/JSON DSL Parser (`dsl_parser.py`):** Loads concise YAML and JSON storyboards using Python stdlib only (delegating to PyYAML automatically if installed).
- **2.5D Flat Cinematic Parallax Engine (`layercut_engine.py`):**
  - Depth-aware virtual camera (`pan_x`, `pan_y`, `zoom`, `easing`) with overscan-cached layer plates and atmospheric horizon haze.
  - Procedural flat-illustration world layers: `sky_gradient`, `celestial` (`sun`, `moon`, `eclipse`), `mountains`, `ocean` (animated shimmer), `architecture` (`temples`, `pyramids`, `ships`, `skyline`, `fortress`, `arches`), `foreground_frame` (`palms`, `hills`, `pillars`, `grass`, `archway`), `particles` (`dust`, `embers`, `stars`, `snow`, `rain`, `birds`), plus external transparent PNG `image_layer`.
  - Clean documentary & editorial typography layers: `title_card`, `lower_third`, `stat_callout`, and `caption_bar` with explicit `anchor` support and `auto_fit` protection.
  - Scene transitions (`cut`, `crossfade`, `wipe_left`, `wipe_up`, `dip_to_black`) and subtle vignette/letterbox finishing.
  - Five curated cinematic palettes (`references/palettes.json`): `nusantara-gold`, `desert-amber`, `nordic-mist`, `cyber-dusk`, `noir-crimson`.
- **Strict Pre-Render DSL Validator (`validate_dsl.py`):**
  - Rejects out-of-range pixel coordinates (`ERROR`), invalid depth/easing/transition/anchor/animation values (`ERROR`), flags pairwise UI/text layer overlaps, unreadable font sizes, text overflow, and aspect-ratio-aware safe zones (`9:16` HUD vs `16:9` 5% canvas bounds).
- **Bounded-Memory Multi-Core CLI Renderer (`render_layercut.py`):**
  - Exports `.mp4` via zero-temp-file FFmpeg rawvideo pipe (`--audio`, `--audio-fit pad|trim|shortest`), compact shared-palette `.gif` (no FFmpeg required), `.png` poster frames, PNG sequences, `--proxy`, `--workers N`, `--show-safezone`, `--cue-sheet`, and `--doctor`.
- **SRT-to-DSL Generator (`srt_to_dsl.py`), 30-Second 9:16 Historical Documentary Demo, 16:9 Diorama Demo, WAV Audio Generator, CI Render Smoke Tests, and Unit Tests.**
