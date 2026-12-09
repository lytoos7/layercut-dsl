# LayerCut DSL Schema (`v1.1.1`)

Storyboards can be authored in **YAML (`.yaml` / `.yml`)** or **JSON (`.json`)**. All spatial coordinates (`x`, `y`, `w`, `h`, `radius`, `font_size`) are **normalized canvas ratios (`0.0` to `1.0`) — NOT pixels**. Out-of-range pixel values are rejected as schema `ERROR`s.

## Top-Level Configuration

```yaml
title: Jalur Rempah Nusantara
width: 1080
height: 1920
fps: 24
palette: nusantara-gold
seed: 1453
vignette: 0.35
letterbox: false
scenes:
  - id: opening_harbor
    duration: 4.5
    transition: cut
    camera:
      pan_x: [-0.04, 0.04]
      pan_y: [0.01, -0.01]
      zoom: [1.0, 1.10]
      easing: ease_in_out
    layers:
      - type: sky_gradient
      - type: celestial
        variant: sun
        x: 0.50
        y: 0.34
        radius: 0.14
        depth: 0.08
```

| Field | Type | Default | Notes |
|---|---|---|---|
| `width`, `height` | `int` | `1080`, `1920` | `1080x1920` (9:16) or `1920x1080` (16:9). |
| `fps` | `int` | `24` | `24` gives smooth cinematic parallax; `15`–`18` renders faster for previews. |
| `palette` | `string` | `"nusantara-gold"` | `nusantara-gold`, `desert-amber`, `nordic-mist`, `cyber-dusk`, `noir-crimson`. |
| `seed` | `int` | `42` | Deterministic seed for procedural ridges, architecture, and particles. |
| `vignette` | `float` | `0.32` | Edge darkening strength (`0.0` to `0.8`). |
| `letterbox` | `bool` | `false` | Optional subtle cinematic top/bottom bars (recommended for 16:9 only). |

## Camera Object (Per Scene)

- `pan_x`: `[start, end]` normalized horizontal travel (recommended `±0.15`, default `[0.0, 0.0]`; the validator warns beyond `±0.15`)
- `pan_y`: `[start, end]` normalized vertical travel (recommended `±0.15`, default `[0.0, 0.0]`; the validator warns beyond `±0.15`)
- `zoom`: `[start, end]` camera zoom multiplier (`0.85` to `1.45`, default `[1.0, 1.06]`)
- `easing`: `"linear"` | `"ease_in_out"` | `"ease_out"` | `"ease_in"` (default `"ease_in_out"`)
- Scene `transition`: `"cut"` | `"crossfade"` | `"wipe_left"` | `"wipe_up"` | `"dip_to_black"` (duration `transition_duration`, default `0.45s`).

## Anchor Points & Layer Categories

### A. 2.5D World Parallax Layers (Affected by `camera` & `depth: 0.0..2.0`)

| Layer Type | Key Parameters | Depth Default | Notes |
|---|---|---:|---|
| `sky_gradient` | `top`, `mid`, `horizon` (palette keys or hex) | `0.0` | Full-canvas multi-stop cinematic sky |
| `celestial` | `variant` (`sun`\|`moon`\|`eclipse`), `x`, `y`, `radius`, `color`, `glow` | `0.08` | Centered at `(x, y)` with radial halo |
| `mountains` | `y` (base horizon), `height`, `ridges` (`1..4`), `color`, `haze` (`0..0.7`), `seed` | `0.28` | Multi-ridge flat illustration peaks |
| `ocean` | `y` (horizon line), `color`, `shimmer_color`, `waves` (`true`\|`false`) | `0.50` | Horizon water with animated shimmer bands |
| `architecture` | `variant` (`temples`\|`pyramids`\|`ships`\|`skyline`\|`fortress`\|`arches`), `y`, `scale`, `count`, `color`, `haze`, `bob` | `0.62` | Procedural flat silhouettes; `ships` gently bob |
| `foreground_frame` | `variant` (`palms`\|`hills`\|`pillars`\|`grass`\|`archway`), `color`, `scale` | `1.22` | Dark foreground framing silhouettes |
| `particles` | `variant` (`dust`\|`embers`\|`stars`\|`snow`\|`rain`\|`birds`), `count`, `color`, `speed` | `0.95` | Deterministic animated atmospheric particles |
| `actor_layer` | `variant` (`traveler`\|`scholar`\|`sailor`\|`rider`\|`crowd`), `motion` (`walk_right`\|`walk_left`\|`stand_breathe`\|`ride_right`\|`none`), `x`, `y`, `scale`, `speed`, `src`/`sprites`, `sprite_fps`, `w`, `haze`, `anchor`, `start`, `end` | `0.88` | Animated 2.5D silhouette or PNG sprite sequence. For sprites, `w` is the sprite width as a canvas-width ratio and `scale` multiplies it; `haze` fogs sprites and silhouettes alike. `anchor: center` (default) treats `(x, y)` as the ground point at the figure's horizontal centre; `top-left` treats it as the figure box's top-left corner |
| `image_layer` | `src`, `x`, `y`, `w`, `anchor` (`center`\|`top-left`), `haze`, `enter`, `exit`, `enter_duration`, `exit_duration`, `start`, `end` | `0.80` | External transparent PNG plate composited in 2.5D space; `enter`/`exit` accept the UI animation names (`fade`, `slide_up`, `slide_left`, `slide_right`, `pop`, `none` / `fade`, `slide_down`, …) |

### B. Screen-Space Typography & Documentary UI Layers (Safe-Zone & Overlap Validated)

| Layer Type | Default `anchor` | What `(x, y)` Refers To | Supports `anchor` Override? |
|---|---|---|---|
| `title_card` | `"center"` | Geometric center of kicker + title + subtitle stack | Yes (`"center"` \| `"top-left"`) |
| `lower_third` | `"top-left"` | Top-left corner of documentary nameplate box (`w`, `h`) | Yes (`"top-left"` \| `"center"`) |
| `stat_callout` | `"center"` | Geometric center of big animated metric + label | Yes (`"center"` \| `"top-left"`) |
| `caption_bar` | `"center"` | Geometric center of frosted narrative subtitle pill (`w`, `h`) | Yes (`"center"` \| `"top-left"`) |

All UI layers support: `start`, `end`, `enter` (`fade`, `slide_up`, `slide_left`, `slide_right`, `pop`, `none`), `enter_duration`, `exit` (`none`, `fade`, `slide_down`, `slide_left`, `slide_right`), `exit_duration`, `allow_overlap`, `auto_fit`. `pop` scales the panel from 55% to full size while fading in.

## Additional Parameters Read by the Engine

| Parameter | Applies To | Meaning |
|---|---|---|
| `palette_overrides` | storyboard root | Map of palette keys to hex colors, merged over the selected palette |
| `font_path`, `font_style` | UI layers | Custom TTF/OTF path and font style (`sans_bold`, `serif_bold`, `mono_bold`) for typography |
| `backdrop` | `title_card` | Draw the frosted panel behind the title stack (default `true`) |
| `panel_bg`, `text_color`, `accent_color` | UI layers, `actor_layer`, `architecture` | Palette key or hex overrides for panel, text, and accent colors |
| `sprite_fps` | `actor_layer` | Frame rate of a `sprites` sequence (default `6`) |
| `shimmer_x` | `ocean` | Horizontal centre (ratio) of the sun-glitter shimmer column |
| `peaks` | `mountains` | Ridge peak density (default `9`) |
| `mid_stop` | `sky_gradient` | Position (ratio) of the middle gradient stop (default `0.48`) |
| `max_width` | `title_card` | Maximum title text width as a canvas-width ratio |

## SVG Backend (`--export-svg` / `--backend resvg`)

The SVG compiler supports the full layer set — including `image_layer` and actor PNG `src`/`sprites` (embedded as `<image>` data URIs), scene transitions, and `enter`/`exit` animations (including `pop`). It is a vector approximation of the Pillow raster: fine procedural detail (temple carvings, ocean shimmer bands) is simplified, and transition blends composite whole frames (including UI) just like the Pillow engine. Haze on `image_layer` and actor sprites is masked by the image's own alpha channel — the compiler embeds a white-RGBA copy of the source (RGB pinned to white, alpha copied) as the mask image, so the fog covers exactly the opaque pixels in CairoSVG, resvg, and browsers alike, with no SVG filter involved. Features that are approximated are announced by the CLI as `[SVG NOTE]` lines; nothing is dropped silently. Rasterization uses in-process CairoSVG when installed, otherwise one `resvg` subprocess per frame.
