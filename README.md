<p align="center"><img src="logo.png" alt="LayerCut DSL logo" width="220"></p>

# 🏔️ LayerCut DSL (`v1.1.2`)

> **Zero-browser 2.5D flat cinematic diorama, parallax, & vector SVG video engine driven by concise YAML.**  
> Turn 40-line YAML storyboards or `.srt` narrations into depth-stratified 9:16 Reels/Shorts/TikTok or 16:9 widescreen establishing shots — with both a fast tight-bbox **Pillow** backend and a **YAML → Vector SVG (`resvg`)** compiler (no Chromium, no Node.js, no PyYAML required).

Packaged in the open `SKILL.md` format for **Gemini**, **Claude**, and **Muse AI**, or runnable directly from the CLI on any CPU-only laptop.

| 2.5D Parallax Preview (`12 fps` GIF stride) | Poster Frame (`nusantara-gold` palette) |
|---|---|
| ![LayerCut 2.5D Parallax Preview](examples/assets/demo_preview.gif) | ![LayerCut Poster Frame](examples/assets/demo_poster.png) |

---

## Why LayerCut DSL?

Writing hundreds of lines of React/CSS for 2.5D historical backgrounds or atmospheric explainers inside headless Chromium is fragile and RAM-hungry. **LayerCut DSL** replaces that stack with a compact, deterministic scene language:

- **Concise YAML/JSON DSL (Zero PyYAML Dependency):** Built-in stdlib YAML parser (automatically delegates to PyYAML if installed) plus full JSON support.
- **Dual Vector SVG + Fast Raster Pipeline:** Export standalone vector SVG frames directly (`--export-svg`) and optionally rasterize via **`resvg`** (`--backend resvg` or `--backend auto`), or render directly with the tight-bbox **Pillow** engine (`--backend pillow`, default) — no browser needed.
- **Fast Tight-BBox 2.5D Parallax Engine:** Static overscan world plates are cropped to their non-transparent bounding boxes (`getbbox()`) and composited directly onto an RGB canvas with per-scene cache eviction and scene-aligned `--workers N` multi-core streaming.
- **Layered Worlds + Animated 2.5D Actors + PNG Plates:** Built-in `sky_gradient`, `celestial`, multi-ridge `mountains` with `haze`, shimmering `ocean`, tiered `architecture` (`temples`, `pyramids`, `ships`, `skyline`, `fortress`, `arches`), animated `actor_layer` (`traveler`, `scholar`, `sailor`, `rider`, `crowd`, or custom PNG `sprites`), `foreground_frame`, `particles`, and custom transparent PNG `image_layer`.
- **Strict, Transparent Pre-Render Validator:** Rejects pixel coordinates (`ERROR`), reports any skipped geometric checks explicitly (`skipped_checks` + `checks-skipped-due-to-coord-error`), detects pairwise UI overlaps, flags unreadable fonts, and validates aspect-ratio-aware safe zones (`9:16` HUD vs `16:9` 5% bounds).

---

## Installation

### 1. Install Python Dependency
From the repository root:
```bash
pip install -r requirements.txt
```
*(Optional: install `ffmpeg` for `.mp4` encoding/muxing and `resvg` if you want `--backend resvg` vector rasterization.)*

### 2. Install as an Agent Skill
Copy `skills/layercut-dsl/` into your agent's skills directory:
- **Gemini / Gemini CLI:** `.gemini/skills/layercut-dsl/` or `~/.gemini/skills/layercut-dsl/`
- **Claude Code:** `.claude/skills/layercut-dsl/` or `~/.claude/skills/layercut-dsl/`
- **Muse AI / Open Agent Standard:** `.agents/skills/layercut-dsl/`

Then install the dependency from inside the copied skill folder (`pip install -r requirements.txt` in that folder). All commands in `SKILL.md` are relative to the skill folder itself, so they work from wherever the skill is installed.

### 3. Or Install with pip
```bash
pip install .
```
This installs the engine modules plus the `layercut-render`, `layercut-validate`, and `layercut-srt` console commands.

---

## Quick Start

> Windows: use `py` instead of `python3`, and type each command on a single line (the `\` line continuations below are POSIX shell syntax).

### 1. Check dependencies & run tests
```bash
python3 skills/layercut-dsl/scripts/render_layercut.py --doctor
python3 -m unittest discover -s tests -v
```

### 2. Strictly validate a YAML storyboard
```bash
python3 skills/layercut-dsl/scripts/validate_dsl.py examples/nusantara_spice_route_30s.yaml --strict
```

### 3. Export standalone vector SVG directly from YAML
```bash
python3 skills/layercut-dsl/scripts/render_layercut.py examples/reel_parallax_preview.yaml \
  --frame 2.8 --export-svg out/temple_scene.svg
```

### 4. Render a fast proxy GIF preview (no FFmpeg required)
```bash
python3 skills/layercut-dsl/scripts/render_layercut.py examples/reel_parallax_preview.yaml \
  --out out/preview.gif --proxy 0.4 --workers 2 --gif-stride 2
```

### 5. Render the 30-second 9:16 documentary as 1080×1920 MP4 + WAV audio + cue sheet
```bash
python3 examples/generate_demo_audio.py --storyboard examples/nusantara_spice_route_30s.yaml --out out/drone_30s.wav

python3 skills/layercut-dsl/scripts/render_layercut.py examples/nusantara_spice_route_30s.yaml \
  --out out/nusantara_spice_route_30s.mp4 \
  --audio out/drone_30s.wav \
  --audio-fit pad \
  --workers 4 \
  --cue-sheet out/sfx_cues.json
```

---

## Scope & Limitations

- **2.5D Diorama & Establishing-Shot Engine (Not Full Character Rigging):** Procedural silhouettes (`architecture`, `actor_layer`) are ideal for atmospheric backgrounds, travel/establishing shots, and stylized historical narration. For hero historical monuments with photorealistic detail (e.g., exact Borobudur carvings) or acting characters, supply custom transparent `.png` artwork via `image_layer` or PNG sprite frames via `actor_layer.sprites`.
- **Dual Backend Status:** Vector SVG compilation (`--export-svg`) and `--backend pillow` (default, ~1.8x–1.9x faster single-core than naive full-frame RGBA compositing) are covered by automated tests. The SVG backend supports the same layer set (including `image_layer`, actor PNG sprites, scene transitions, and enter/exit animations), but it is a vector approximation of the Pillow raster — see the SVG Backend Notes in `SKILL.md`. Rasterizing via `--backend resvg` uses in-process CairoSVG when installed; otherwise it spawns one `resvg` subprocess per frame and is considerably slower.
- **Built-In YAML Subset:** Zero-dependency YAML supports nested maps, lists, inline arrays/dicts, quoted strings, numbers, booleans, `null`, and comments. Install `PyYAML` for advanced YAML anchors/aliases (`&` / `*`).

---

## Changelog & License

See [CHANGELOG.md](CHANGELOG.md). Licensed under the [LayerCut DSL Commercial License](LICENSE) — you own the videos you render; redistribution of the software itself is not permitted.
