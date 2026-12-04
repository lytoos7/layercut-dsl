---
name: layercut-dsl
description: Creates deterministic 2.5D flat cinematic illustration, parallax diorama, and establishing-shot videos (9:16 Reels/Shorts/TikTok or 16:9 YouTube) from concise YAML or JSON storyboards using pure Python + Pillow, vector SVG export (--export-svg), optional resvg rasterization (--backend resvg), and optional FFmpeg — with zero Chromium, Node.js, or PyYAML required. Renders depth-stratified worlds (sky gradients, suns/moons, layered mountains, shimmering oceans, stepped monuments, animated 2.5D actor silhouettes/PNG sprites, foreground framing, particles, external PNG plates) plus documentary typography and multi-core MP4/GIF/SVG exports. Use when producing flat cinematic documentaries, 2.5D parallax explainers, historical shorts, or lightweight programmatic videos.
---

# LayerCut DSL (Zero-Browser 2.5D Flat Cinematic Parallax Engine)

Build atmospheric **2.5D flat cinematic illustration dioramas and establishing shots** from concise 30–80 line YAML (or JSON) storyboards — with both a fast tight-bbox Pillow raster backend and a true **YAML → Vector SVG (`--export-svg` / `--backend resvg`)** pipeline.

## Workflow

1. **Check environment (optional):**
   ```bash
   python3 skills/layercut-dsl/scripts/render_layercut.py --doctor
   ```
2. **Author or Generate a YAML Storyboard** following `references/dsl-schema.md` and `references/palettes.json`:
   - Write directly in YAML (preferred) or JSON, or bootstrap from narration subtitles:
     ```bash
     python3 skills/layercut-dsl/scripts/srt_to_dsl.py narration.srt --out storyboard.yaml --palette nusantara-gold
     ```
   - Layer your scene back-to-front by `depth`:
     - `0.00–0.10`: `sky_gradient`, `celestial`
     - `0.20–0.45`: distant `mountains` (with `haze: 0.25–0.45`)
     - `0.50–0.85`: `ocean`, `architecture` (`temples`, `pyramids`, `ships`, `skyline`, `fortress`, `arches`), or bespoke transparent PNG `image_layer`
     - `0.85–1.05`: animated `actor_layer` (`traveler`, `scholar`, `sailor`, `rider`, `crowd`, or external PNG `sprites`) + `particles`
     - `1.10–1.35`: silhouetted `foreground_frame` (`palms`, `hills`, `pillars`, `grass`, `archway`)
     - Screen-space UI: `title_card`, `lower_third`, `stat_callout`, `caption_bar`
   - Keep `9:16` UI layers inside `x: 0.06–0.81`, `y: 0.15–0.72` and avoid placing `caption_bar` directly over the silhouette apex of monuments.
3. **Validate Strictly BEFORE Rendering:**
   ```bash
   python3 skills/layercut-dsl/scripts/validate_dsl.py storyboard.yaml --strict
   ```
   Rejects pixel coordinates (`ERROR`), runs non-geometric checks even when coordinates fail, and explicitly reports any skipped geometric checks (`skipped_checks` + `checks-skipped-due-to-coord-error`).
4. **Render SVG, Fast Proxy Preview, or Multi-Core Final MP4:**
   ```bash
   # Compile standalone vector SVG directly from YAML
   python3 skills/layercut-dsl/scripts/render_layercut.py storyboard.yaml --frame 1.0 --export-svg frame.svg

   # Fast 40% proxy animated GIF (works without FFmpeg!)
   python3 skills/layercut-dsl/scripts/render_layercut.py storyboard.yaml --out preview.gif --proxy 0.4 --gif-stride 2 --workers 2

   # Full 1080x1920 H.264 MP4 + audio + cue sheet (--backend pillow [default] | resvg [experimental] | auto)
   python3 skills/layercut-dsl/scripts/render_layercut.py storyboard.yaml \
     --out final_doc.mp4 \
     --backend auto \
     --audio narration.mp3 \
     --audio-fit pad \
     --workers 4 \
     --cue-sheet sfx_cues.json
   ```
