# Changelog

All notable changes to `layercut-dsl` will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.1.3] - 2026-12-09

### Fixed
- **Non-list `layers` is now a validation error:** an explicit `layers:` null (or a string/number/mapping) previously produced only an `empty-scene` warning with `valid: True`, then crashed both renderers with `TypeError: 'NoneType' object is not iterable`. The validator now reports `invalid-layers-type`; an empty or missing `layers` still yields the `empty-scene` warning. As defence in depth, the layer loops in `layercut_engine.py` and `svg_compiler.py` iterate `scene.get("layers") or []`, so a null renders as an empty scene even when validation is bypassed.
- **`dump_yaml_stdlib` nested-list corruption:** a non-empty list inside a list (e.g. `grid: [[1, 2], [3, 4]]`) was serialized as the quoted string `"[1, 2]"` and re-parsed as a string. Nested lists are now emitted as indented blocks and round-trip intact through both the stdlib parser and PyYAML.

### Changed
- **CI:** the cross-platform regression step now runs rounds 2–5 as a single combined `-k r2_ -k r3_ -k r4_ -k r5_` invocation. Sequential commands under PowerShell let an early round's failure be masked by a later round's success, because only the last command's exit code decided the step.

## [1.1.2] - 2026-12-09

### Fixed
- **Validator can no longer crash on a degenerate canvas:** `width`/`height` of `0` (or `false`) previously flowed into `measure_ui_layer_layout`, which divides by the canvas size and raised `ZeroDivisionError` instead of returning a report. `_safe_int` now rejects booleans, and after an `invalid-dimensions`/`invalid-fps` error the validator continues its remaining checks with safe defaults (1080x1920 @ 24fps).
- **Explicit YAML null is a validation error on numeric fields:** a present-but-null value (`haze:`, `seed:`, `transition_duration:`, layer timing fields, coordinates/dimensions/`depth`) used to slip past the `is not None` guards and crash the engines at render time (`float(None)`). Null now fails the same type rules as any other non-number.
- **`scale` must be positive:** the validator rejects `scale <= 0` (`invalid-render-field-range`), and the skyline plate loops in both engines floor their step (`max(8.0, ...)`, plus floored window steps in the SVG compiler) so a non-positive scale can never stall rendering even when validation is bypassed.
- **Coordinate checks use `_is_number` consistently:** numeric strings such as `x: "0.5"` previously passed through `float()`; coordinates, dimensions, and `depth` now reject strings, booleans, and null alike.
- **SVG actor anchor parity:** the procedural silhouette in `svg_compiler.py` now honours `anchor: "top-left"` exactly like the Pillow engine (ground point offset by +24/+134 units at scale 1.0); it was previously only applied to PNG sprites.
- **`dump_yaml_stdlib` empty-container corruption:** an empty dict inside a list (or an empty dict/list as a value inside a list item's mapping) was serialized as the quoted string `"{}"` / `"[]"` and re-parsed as a string. Empty containers now round-trip as `{}` / `[]`.

### Changed
- **CI:** the cross-platform regression matrix now runs the round-2, round-3, and round-4 audit regression tests (one `-k` invocation per round) instead of round 2 only.

## [1.1.1] - 2026-12-09

### Fixed
- **SVG haze mask no longer depends on an SVG filter:** the mask image is now a pre-rendered white-RGBA copy of the source (RGB pinned to white, alpha copied from the source) embedded as a PNG data URI, replacing the `feColorMatrix` filter normalisation. CairoSVG — the preferred in-process rasterizer — does not implement `feColorMatrix`, so the old mask silently depended on renderer-specific behaviour; the mask value now equals the source alpha in CairoSVG, resvg, and browsers alike.
- **Validator render-field types:** the validator now type-checks every numeric field the engines convert at render time (`seed`, `vignette`, `scale`, `haze`, `glow`, `ridges`, `peaks`, `count`, `speed`, `sprite_fps`, `mid_stop`, `shimmer_x`, at layer level and `seed`/`vignette` at storyboard level). Mistyped values fail validation instead of crashing the renderer mid-frame.
- **Bool is not a number:** `width`/`height`/`fps`, scene `duration`, camera `pan_x`/`pan_y`/`zoom`, and layer coordinates/dimensions/`depth` now reject booleans through the same `_is_number` check as the other numeric fields (`fps: true` previously validated as 1 fps).

### Changed
- **License:** the LayerCut DSL Commercial License now states its scope per buyer — one license covers one buyer (an individual or a single company) across that buyer's own projects — and lists CairoSVG (LGPL-3.0) among the optional third-party components.

## [1.1.0] - 2026-12-07

### Added
- **Complete SVG backend:** `image_layer` rendering (assets embedded as data URIs), actor PNG `src`/`sprites` support, scene transitions (`crossfade`, `wipe_left`, `wipe_up`, `dip_to_black`), and UI/world `enter`/`exit` animations (including `pop`) in `svg_compiler.py`. Procedural variants `palms`, `grass`, `archway`, `skyline`, `arches`, `birds`, `rain`, `snow`, and `embers` now render their own geometry instead of generic fallbacks. Features the SVG backend approximates are announced as `[SVG NOTE]` lines.
- **In-process SVG rasterization:** `--backend resvg`/`auto` now prefers CairoSVG (optional dependency) over one `resvg` subprocess per frame.
- **Working `pip install .`:** functional `pyproject.toml` with build system, module discovery, `layercut-render` / `layercut-validate` / `layercut-srt` console commands, and the palette reference installed alongside.
- **Implemented `enter: pop`** (scale + fade) for UI layers, `enter`/`exit` animations for `image_layer`, and `anchor`/`scale`/`haze` handling for PNG-sprite `actor_layer`s.

### Fixed
- **Agent Skill installation:** all `SKILL.md` commands are now relative to the skill folder, and the skill ships its own `requirements.txt`.
- **Multiprocessing on macOS/Windows:** every script bootstraps `sys.path` from its own file location, so `spawn` workers can import sibling modules.
- **FFmpeg pipe deadlock & crash:** stderr is drained concurrently while frames are written, and `BrokenPipeError` (e.g. `--audio-fit shortest` with short audio) is handled gracefully.
- **Silent backend fallback:** sequential fallback rendering now honours the requested backend instead of silently switching to Pillow.
- **YAML round-trip safety:** the stdlib dumper quotes strings that would re-parse as another type (leading `-`, numeric strings, `~`, reserved words, surrounding whitespace/quotes); the stdlib parser aligns YAML 1.1 booleans with PyYAML, accepts tight inline maps (`{a: 1}`), and errors on unparsed trailing content.
- **SRT conversion sync:** numeric-only captions are preserved, intro silence before the first cue is represented, and the 1.2s minimum-duration clamp that drifted scenes from the narration timeline is removed.
- **Validator robustness:** malformed types (non-numeric dimensions/durations/camera values, non-mapping scenes/layers) produce validation errors instead of crashes; `actor_layer`/`image_layer` timing windows are validated.
- **Spec alignment:** landscape safe-zone is 5% everywhere (engine, validator, docs); camera pan warning threshold is ±0.15 and zoom range is [0.85, 1.45] in validator and schema alike; `title_card`/`lower_third`/`stat_callout` report real text overflow, and `lower_third` measurement accounts for the accent bar width.
- **Continuous parallax:** the overscan plate is sized from the storyboard's pan/depth/zoom ranges, so high-depth layers no longer freeze mid-scene at the viewport clamp.
- **Font resolution:** corrected the macOS Georgia path (Supplemental folder), removed a non-standard container font path, and raised the Pillow floor to >=10.1.0 (required for sized `load_default()` fallback).

### Changed
- **License:** LayerCut DSL is now distributed under the LayerCut DSL Commercial License (see `LICENSE`). Rendered outputs remain fully yours; redistribution of the software itself is not permitted.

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
