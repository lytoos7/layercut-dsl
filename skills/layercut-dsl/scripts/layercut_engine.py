#!/usr/bin/env python3
"""
layercut_engine.py (v1.1.3): High-speed zero-browser 2.5D flat cinematic
illustration & parallax rendering engine built on Python 3.10+ and Pillow.

Performance architecture (v1.0.1):
- Composites directly onto an RGB canvas (avoiding per-frame 8MB RGBA allocations
  and final RGBA->RGB conversion overhead).
- Crops every static overscan world plate to its tight non-transparent bounding box
  (`getbbox()`) so parallax resampling only scales & pastes pixels that actually exist.
- Caches tight-cropped UI layer patches and evicts previous scene plates automatically.
- Supports procedural 2.5D subjects & PNG sprite sequences via `actor_layer`.
"""

import json
import math
import random
import site
import sys
import sysconfig
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont


def _palettes_candidates() -> list[Path]:
    """Every location palettes.json may live in, in priority order.

    Covers the repo / Agent Skill layout, a regular `pip install .`
    (data-files land under the installation prefix / sysconfig data path),
    and `pip install --user .` / `--target` style installs, where pip
    places data files under `site.getuserbase()` instead of `sys.prefix`.
    """
    here = Path(__file__).resolve().parent
    candidates = [
        here.parent / "references" / "palettes.json",   # repo / Agent Skill layout
        here / "palettes.json",                          # bundled next to the module
        Path(sys.prefix) / "layercut_dsl" / "palettes.json",  # pip data-files layout
    ]
    try:
        candidates.append(Path(sysconfig.get_path("data")) / "layercut_dsl" / "palettes.json")
    except Exception:
        pass
    try:
        user_base = site.getuserbase()
        if user_base:
            candidates.append(Path(user_base) / "layercut_dsl" / "palettes.json")
    except Exception:
        pass
    # De-duplicate while preserving priority order.
    seen: set[str] = set()
    unique: list[Path] = []
    for cand in candidates:
        key = str(cand)
        if key not in seen:
            seen.add(key)
            unique.append(cand)
    return unique


def _resolve_palettes_path() -> Path:
    """Locate palettes.json in the repo/skill layout or a pip installation."""
    candidates = _palettes_candidates()
    for cand in candidates:
        if cand.exists():
            return cand
    return candidates[0]


PALETTES_PATH = _resolve_palettes_path()

SAFEZONE_9_16 = {"x1": 0.056, "y1": 0.145, "x2": 0.815, "y2": 0.720}
SAFEZONE_LANDSCAPE = {"x1": 0.05, "y1": 0.05, "x2": 0.95, "y2": 0.95}

WORLD_LAYERS = {
    "sky_gradient",
    "celestial",
    "mountains",
    "ocean",
    "architecture",
    "actor_layer",
    "foreground_frame",
    "particles",
    "image_layer",
}
UI_LAYERS = {"title_card", "lower_third", "stat_callout", "caption_bar"}
SUPPORTED_LAYERS = WORLD_LAYERS | UI_LAYERS

SUPPORTED_TRANSITIONS = {"cut", "crossfade", "wipe_left", "wipe_up", "dip_to_black"}
SUPPORTED_EASINGS = {"linear", "ease_in_out", "ease_out", "ease_in"}
SUPPORTED_UI_ENTERS = {"fade", "slide_up", "slide_left", "slide_right", "pop", "none"}
SUPPORTED_UI_EXITS = {"none", "fade", "slide_down", "slide_left", "slide_right"}
SUPPORTED_ANCHORS = {"center", "top-left"}
SUPPORTED_ACTOR_MOTIONS = {"walk_right", "walk_left", "stand_breathe", "ride_right", "none"}

SUPPORTED_VARIANTS = {
    "celestial": {"sun", "moon", "eclipse"},
    "architecture": {"temples", "pyramids", "ships", "skyline", "fortress", "arches"},
    "actor_layer": {"traveler", "scholar", "sailor", "rider", "crowd"},
    "foreground_frame": {"palms", "hills", "pillars", "grass", "archway"},
    "particles": {"dust", "embers", "stars", "snow", "rain", "birds"},
}

DEFAULT_DEPTH = {
    "sky_gradient": 0.0, "celestial": 0.08, "mountains": 0.28,
    "ocean": 0.50, "architecture": 0.62, "actor_layer": 0.88,
    "image_layer": 0.80, "foreground_frame": 1.22, "particles": 0.95,
}

DEFAULT_ANCHOR = {
    "title_card": "center",
    "lower_third": "top-left",
    "stat_callout": "center",
    "caption_bar": "center",
    "image_layer": "center",
    "actor_layer": "center",
}

FONT_CANDIDATES = {
    "sans_bold": [
        "/usr/share/fonts/opentype/urw-base35/NimbusSans-Bold.otf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/segoeuib.ttf",
    ],
    "serif_bold": [
        "/usr/share/fonts/opentype/urw-base35/P052-Bold.otf",
        "/usr/share/fonts/opentype/urw-base35/C059-Bold.otf",
        "/usr/share/fonts/opentype/urw-base35/NimbusRoman-Bold.otf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
        "/System/Library/Fonts/Supplemental/Georgia Bold.ttf",
        "/System/Library/Fonts/Supplemental/Georgia.ttf",
        "C:/Windows/Fonts/georgiab.ttf",
    ],
    "mono_bold": [
        "/usr/share/fonts/opentype/urw-base35/NimbusMonoPS-Bold.otf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Bold.ttf",
        "/System/Library/Fonts/Courier.ttc",
        "C:/Windows/Fonts/consolab.ttf",
    ],
}

_FONT_CACHE: dict[tuple[str, int], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}
_RESOLVED_FONT_PATHS: dict[str, str | None] = {}


def load_palettes(path: Path = PALETTES_PATH) -> dict[str, dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data["palettes"]


def hex_to_rgb(spec: str, palette: dict[str, Any]) -> tuple[int, int, int]:
    resolved = palette.get(spec, spec) if spec else "#101820"
    if not isinstance(resolved, str):
        resolved = "#101820"
    s = resolved.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) >= 6:
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    return (16, 24, 32)


def blend_rgb(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, float(t)))
    return (
        int(round(c1[0] + (c2[0] - c1[0]) * t)),
        int(round(c1[1] + (c2[1] - c1[1]) * t)),
        int(round(c1[2] + (c2[2] - c1[2]) * t)),
    )


def with_haze(spec: str, palette: dict[str, Any], haze: float = 0.0, alpha: int = 255) -> tuple[int, int, int, int]:
    base = hex_to_rgb(spec, palette)
    if haze > 0.0:
        fog = hex_to_rgb("haze_color", palette)
        base = blend_rgb(base, fog, min(0.85, haze))
    return (base[0], base[1], base[2], max(0, min(255, int(alpha))))


def get_font(style: str = "sans_bold", size: int = 42, custom_path: str | None = None):
    size = max(10, int(round(size)))
    key = (custom_path or style, size)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]

    font_file = custom_path if (custom_path and Path(custom_path).exists()) else None
    if font_file is None:
        if style not in _RESOLVED_FONT_PATHS:
            found = None
            for cand in FONT_CANDIDATES.get(style, []) + FONT_CANDIDATES["sans_bold"]:
                if Path(cand).exists():
                    found = cand
                    break
            _RESOLVED_FONT_PATHS[style] = found
        font_file = _RESOLVED_FONT_PATHS[style]

    if font_file:
        try:
            fnt = ImageFont.truetype(font_file, size=size)
            _FONT_CACHE[key] = fnt
            return fnt
        except OSError:
            pass

    try:
        fnt = ImageFont.load_default(size=size)
    except TypeError:
        fnt = ImageFont.load_default()
    _FONT_CACHE[key] = fnt
    return fnt


def apply_easing(t: float, easing: str = "ease_in_out") -> float:
    t = max(0.0, min(1.0, float(t)))
    if easing == "linear":
        return t
    if easing == "ease_out":
        return 1.0 - (1.0 - t) ** 3
    if easing == "ease_in":
        return t ** 3
    return 4 * t * t * t if t < 0.5 else 1.0 - ((-2 * t + 2) ** 3) / 2.0


def resolve_anchor_center(x_px: float, y_px: float, box_w: float, box_h: float, anchor: str) -> tuple[float, float]:
    if anchor == "top-left":
        return (x_px + box_w / 2.0, y_px + box_h / 2.0)
    return (x_px, y_px)


def wrap_text_to_width(draw: ImageDraw.ImageDraw, text: str, font, max_w: float) -> list[str]:
    lines: list[str] = []
    for para in str(text).split("\n"):
        words = para.split()
        if not words:
            lines.append("")
            continue
        cur = words[0]
        for w in words[1:]:
            test = f"{cur} {w}"
            bb = draw.textbbox((0, 0), test, font=font)
            if (bb[2] - bb[0]) <= max_w:
                cur = test
            else:
                lines.append(cur)
                cur = w
        lines.append(cur)
    return lines


def measure_ui_layer_layout(layer: dict[str, Any], width: int, height: int) -> dict[str, Any]:
    """Measure exact normalized bounding box & auto-fit font metrics for any UI layer."""
    ltype = layer.get("type", "")
    scale = min(width, height) / 1080.0
    dummy = ImageDraw.Draw(Image.new("RGBA", (16, 16)))
    auto_fit = bool(layer.get("auto_fit", True))

    if ltype == "title_card":
        max_w_ratio = float(layer.get("max_width", 0.74 if height > width else 0.80))
        max_w_px = max_w_ratio * width
        title_str = str(layer.get("title", "")).strip()
        kicker_str = str(layer.get("kicker", "")).strip()
        sub_str = str(layer.get("subtitle", "")).strip()

        base_t_size = max(14, int(round(float(layer.get("font_size", 0.044 if height > width else 0.068)) * height)))
        eff_t_size = base_t_size
        t_style = layer.get("font_style", "serif_bold")
        f_path = layer.get("font_path")

        t_font = get_font(t_style, eff_t_size, f_path)
        t_lines = wrap_text_to_width(dummy, title_str, t_font, max_w_px) if title_str else []
        if auto_fit and len(t_lines) > 3:
            for cand in range(base_t_size - 2, max(12, int(base_t_size * 0.55)) - 1, -2):
                tf = get_font(t_style, cand, f_path)
                tl = wrap_text_to_width(dummy, title_str, tf, max_w_px)
                t_font, t_lines, eff_t_size = tf, tl, cand
                if len(tl) <= 3:
                    break
        title_overflows = len(t_lines) > 3

        k_size = max(12, int(round(eff_t_size * 0.36)))
        k_font = get_font("mono_bold", k_size, f_path)
        s_size = max(12, int(round(eff_t_size * 0.48)))
        s_font = get_font("sans_bold", s_size, f_path)
        s_lines = wrap_text_to_width(dummy, sub_str, s_font, max_w_px) if sub_str else []

        block_w = 0.0
        block_h = 0.0
        gap = max(8, int(round(16 * scale)))

        if kicker_str:
            kb = dummy.textbbox((0, 0), kicker_str.upper(), font=k_font)
            block_w = max(block_w, kb[2] - kb[0])
            block_h += (kb[3] - kb[1]) + gap

        t_lh = int(round(eff_t_size * 1.18))
        for ln in t_lines:
            bb = dummy.textbbox((0, 0), ln, font=t_font)
            block_w = max(block_w, bb[2] - bb[0])
        block_h += len(t_lines) * t_lh
        block_h += max(10, int(round(20 * scale)))

        s_lh = int(round(s_size * 1.28))
        for ln in s_lines:
            bb = dummy.textbbox((0, 0), ln, font=s_font)
            block_w = max(block_w, bb[2] - bb[0])
        if s_lines:
            block_h += gap // 2 + len(s_lines) * s_lh

        pad_x = max(16, int(round(28 * scale)))
        pad_y = max(14, int(round(24 * scale)))
        raw_box_w = block_w + pad_x * 2
        box_w = min(width * 0.94, raw_box_w)
        # Horizontal overflow must be judged BEFORE the clamp: once box_w is
        # clamped to 94% of the canvas, `box_w > width` can never be true, so
        # an unbreakable word wider than the box used to pass silently. The
        # content overflows whenever the unclamped width exceeds the box the
        # text will actually be drawn into.
        title_h_overflows = raw_box_w > box_w + 0.5
        box_h = block_h + pad_y * 2
        anchor = layer.get("anchor", DEFAULT_ANCHOR["title_card"])
        cx, cy = resolve_anchor_center(float(layer.get("x", 0.44 if height > width else 0.50)) * width,
                                       float(layer.get("y", 0.34 if height > width else 0.44)) * height,
                                       box_w, box_h, anchor)
        return {
            "x1": (cx - box_w / 2.0) / width, "y1": (cy - box_h / 2.0) / height,
            "x2": (cx + box_w / 2.0) / width, "y2": (cy + box_h / 2.0) / height,
            "cx": cx, "cy": cy, "box_w": box_w, "box_h": box_h,
            "k_font": k_font, "t_font": t_font, "s_font": s_font,
            "t_lines": t_lines, "s_lines": s_lines, "t_lh": t_lh, "s_lh": s_lh,
            "eff_font_px": eff_t_size, "base_font_px": base_t_size,
            "overflows": title_overflows or title_h_overflows or box_h > height,
        }

    if ltype == "lower_third":
        box_w = float(layer.get("w", 0.68 if height > width else 0.44)) * width
        box_h = float(layer.get("h", 0.11 if height > width else 0.16)) * height
        anchor = layer.get("anchor", DEFAULT_ANCHOR["lower_third"])
        cx, cy = resolve_anchor_center(float(layer.get("x", 0.08)) * width,
                                       float(layer.get("y", 0.58 if height > width else 0.76)) * height,
                                       box_w, box_h, anchor)
        title_str = str(layer.get("title", "")).strip()
        sub_str = str(layer.get("subtitle", "")).strip()
        base_t = max(14, int(round(float(layer.get("font_size", 0.024 if height > width else 0.036)) * height)))
        eff_t = base_t
        f_path = layer.get("font_path")
        pad_in = max(14, int(round(24 * scale)))
        # Text starts after the accent bar (see _get_ui_patch), so the bar
        # width must be subtracted from the available text width here too.
        bar_w = max(6, int(round(10 * scale)))
        text_x0 = bar_w + pad_in * 0.85
        avail_w = box_w - text_x0 - pad_in
        t_font = get_font("sans_bold", eff_t, f_path)
        if auto_fit and title_str:
            while eff_t > 12 and (dummy.textbbox((0, 0), title_str, font=t_font)[2] > avail_w):
                eff_t -= 2
                t_font = get_font("sans_bold", eff_t, f_path)
        s_size = max(12, int(round(eff_t * 0.68)))
        s_font = get_font("mono_bold", s_size, f_path)
        lt_overflows = bool(title_str) and dummy.textbbox((0, 0), title_str, font=t_font)[2] > avail_w
        if sub_str and dummy.textbbox((0, 0), sub_str.upper(), font=s_font)[2] > avail_w:
            lt_overflows = True
        return {
            "x1": (cx - box_w / 2.0) / width, "y1": (cy - box_h / 2.0) / height,
            "x2": (cx + box_w / 2.0) / width, "y2": (cy + box_h / 2.0) / height,
            "cx": cx, "cy": cy, "box_w": box_w, "box_h": box_h,
            "t_font": t_font, "s_font": s_font, "pad_in": pad_in,
            "eff_font_px": eff_t, "base_font_px": base_t,
            "overflows": lt_overflows,
        }

    if ltype == "stat_callout":
        val_str = str(layer.get("value", "100%")).strip()
        lbl_str = str(layer.get("label", "")).strip()
        f_path = layer.get("font_path")
        base_v = max(20, int(round(float(layer.get("font_size", 0.072 if height > width else 0.11)) * height)))
        v_font = get_font("sans_bold", base_v, f_path)
        l_size = max(14, int(round(base_v * 0.30)))
        l_font = get_font("mono_bold", l_size, f_path)
        vb = dummy.textbbox((0, 0), val_str, font=v_font)
        lb = dummy.textbbox((0, 0), lbl_str.upper(), font=l_font) if lbl_str else (0, 0, 0, 0)
        pad_x = max(20, int(round(36 * scale)))
        pad_y = max(14, int(round(24 * scale)))
        box_w = max(vb[2] - vb[0], lb[2] - lb[0]) + pad_x * 2
        box_h = (vb[3] - vb[1]) + (lb[3] - lb[1] + max(10, int(round(16 * scale))) if lbl_str else 0) + pad_y * 2
        anchor = layer.get("anchor", DEFAULT_ANCHOR["stat_callout"])
        cx, cy = resolve_anchor_center(float(layer.get("x", 0.44 if height > width else 0.50)) * width,
                                       float(layer.get("y", 0.38)) * height,
                                       box_w, box_h, anchor)
        return {
            "x1": (cx - box_w / 2.0) / width, "y1": (cy - box_h / 2.0) / height,
            "x2": (cx + box_w / 2.0) / width, "y2": (cy + box_h / 2.0) / height,
            "cx": cx, "cy": cy, "box_w": box_w, "box_h": box_h,
            "v_font": v_font, "l_font": l_font, "pad_y": pad_y,
            "eff_font_px": base_v, "base_font_px": base_v,
            "overflows": box_w > width or box_h > height,
        }

    # caption_bar
    box_w = float(layer.get("w", 0.72 if height > width else 0.74)) * width
    box_h = float(layer.get("h", 0.13 if height > width else 0.16)) * height
    anchor = layer.get("anchor", DEFAULT_ANCHOR["caption_bar"])
    cx, cy = resolve_anchor_center(float(layer.get("x", 0.44 if height > width else 0.50)) * width,
                                   float(layer.get("y", 0.62 if height > width else 0.84)) * height,
                                   box_w, box_h, anchor)
    text_str = str(layer.get("text", "")).strip()
    base_sz = max(12, int(round(float(layer.get("font_size", 0.022 if height > width else 0.032)) * height)))
    f_path = layer.get("font_path")
    pad_x = max(16, int(round(26 * scale)))
    pad_y = max(12, int(round(18 * scale)))
    avail_h = max(16.0, box_h - pad_y * 2)

    def layout_cap(fsz: int):
        cf = get_font("sans_bold", fsz, f_path)
        wl = wrap_text_to_width(dummy, text_str, cf, max(40.0, box_w - pad_x * 2)) if text_str else []
        lh = int(round(fsz * 1.30))
        return cf, wl, lh, len(wl) * lh

    cf, wl, lh, needed = layout_cap(base_sz)
    eff_sz = base_sz
    overflows = needed > avail_h
    if overflows and auto_fit and text_str:
        for cand in range(base_sz - 2, max(12, int(base_sz * 0.55)) - 1, -2):
            cf, wl, lh, needed = layout_cap(cand)
            eff_sz = cand
            if needed <= avail_h:
                overflows = False
                break

    return {
        "x1": (cx - box_w / 2.0) / width, "y1": (cy - box_h / 2.0) / height,
        "x2": (cx + box_w / 2.0) / width, "y2": (cy + box_h / 2.0) / height,
        "cx": cx, "cy": cy, "box_w": box_w, "box_h": box_h,
        "c_font": cf, "lines": wl, "lh": lh,
        "eff_font_px": eff_sz, "base_font_px": base_sz,
        "overflows": overflows,
    }


# ==============================================================================
# PROCEDURAL FLAT CINEMATIC ILLUSTRATION GENERATORS (OVERSCAN PLATES)
# ==============================================================================
def render_sky_plate(pw: int, ph: int, layer: dict[str, Any], palette: dict[str, Any]) -> Image.Image:
    c_top = hex_to_rgb(layer.get("top", "sky_top"), palette)
    c_mid = hex_to_rgb(layer.get("mid", "sky_mid"), palette)
    c_hor = hex_to_rgb(layer.get("horizon", "sky_horizon"), palette)
    mid_stop = float(layer.get("mid_stop", 0.48))

    strip = Image.new("RGB", (1, ph))
    px = strip.load()
    for y in range(ph):
        u = y / max(1, ph - 1)
        if u <= mid_stop:
            c = blend_rgb(c_top, c_mid, u / max(0.01, mid_stop))
        else:
            c = blend_rgb(c_mid, c_hor, (u - mid_stop) / max(0.01, 1.0 - mid_stop))
        px[0, y] = c
    return strip.resize((pw, ph), Image.Resampling.BILINEAR)


def render_celestial_plate(pw: int, ph: int, ox: int, oy: int, vw: int, vh: int, layer: dict[str, Any], palette: dict[str, Any]) -> Image.Image:
    plate = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
    variant = layer.get("variant", "sun")
    cx = ox + float(layer.get("x", 0.50)) * vw
    cy = oy + float(layer.get("y", 0.34)) * vh
    rad = float(layer.get("radius", 0.13)) * min(vw, vh)
    col = hex_to_rgb(layer.get("color", "sun_color"), palette)
    glow = float(layer.get("glow", 0.65))

    d = ImageDraw.Draw(plate)
    if glow > 0.0:
        for mult, a_fac in [(2.6, 0.08), (2.0, 0.13), (1.55, 0.20), (1.22, 0.30)]:
            rr = rad * mult
            a = int(round(255 * a_fac * min(1.0, glow)))
            d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=(col[0], col[1], col[2], a))

    if variant == "sun":
        d.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=(col[0], col[1], col[2], 255))
    elif variant == "moon":
        sz = int(round(rad * 2.4))
        m_img = Image.new("RGBA", (sz, sz), (0, 0, 0, 0))
        md = ImageDraw.Draw(m_img)
        mc = sz / 2.0
        md.ellipse([mc - rad, mc - rad, mc + rad, mc + rad], fill=(col[0], col[1], col[2], 255))
        cut_mask = Image.new("L", (sz, sz), 255)
        cd = ImageDraw.Draw(cut_mask)
        cd.ellipse([mc - rad * 0.55, mc - rad * 1.15, mc + rad * 1.35, mc + rad * 0.75], fill=0)
        cur_a = m_img.split()[3]
        m_img.putalpha(ImageChops.darker(cur_a, cut_mask))
        plate.alpha_composite(m_img, (int(round(cx - mc)), int(round(cy - mc))))
    elif variant == "eclipse":
        d.ellipse([cx - rad * 1.07, cy - rad * 1.07, cx + rad * 1.07, cy + rad * 1.07], fill=(col[0], col[1], col[2], 240))
        sky_c = hex_to_rgb("sky_top", palette)
        d.ellipse([cx - rad * 0.96, cy - rad * 0.96, cx + rad * 0.96, cy + rad * 0.96], fill=(sky_c[0], sky_c[1], sky_c[2], 255))

    return plate


def render_mountains_plate(pw: int, ph: int, ox: int, oy: int, vw: int, vh: int, layer: dict[str, Any], palette: dict[str, Any], base_seed: int) -> Image.Image:
    plate = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
    d = ImageDraw.Draw(plate)
    ridges = max(1, min(4, int(layer.get("ridges", 2))))
    base_y = oy + float(layer.get("y", 0.64)) * vh
    amp_h = float(layer.get("height", 0.20)) * vh
    base_col = layer.get("color", "far_layer")
    base_haze = float(layer.get("haze", 0.25))
    seed = int(layer.get("seed", base_seed))

    for ri in range(ridges):
        rng = random.Random(seed + ri * 409)
        frac = ri / max(1, ridges - 1) if ridges > 1 else 1.0
        ridge_y = base_y + (ri - (ridges - 1) * 0.4) * (amp_h * 0.28)
        ridge_h = amp_h * (1.0 - frac * 0.22)
        haze = max(0.0, base_haze * (1.0 - frac * 0.55))
        col = with_haze(base_col, palette, haze=haze, alpha=255)
        if ri > 0:
            col = (
                max(0, int(col[0] * (1.0 - 0.14 * frac))),
                max(0, int(col[1] * (1.0 - 0.14 * frac))),
                max(0, int(col[2] * (1.0 - 0.14 * frac))),
                255,
            )

        steps = max(12, int(layer.get("peaks", 9)) * 2)
        pts = [(0.0, float(ph))]
        phase1 = rng.uniform(0, math.pi * 2)
        phase2 = rng.uniform(0, math.pi * 2)
        for s in range(steps + 1):
            u = s / steps
            x = u * pw
            wave = (
                0.55 * abs(math.sin(u * math.pi * (2.6 + ri * 0.7) + phase1))
                + 0.30 * abs(math.sin(u * math.pi * (5.8 + ri * 1.1) + phase2))
                + rng.uniform(-0.08, 0.12)
            )
            y = ridge_y - ridge_h * max(0.05, wave)
            pts.append((x, y))
        pts.append((float(pw), float(ph)))
        d.polygon(pts, fill=col)

    return plate


def render_ocean_plate(pw: int, ph: int, ox: int, oy: int, vw: int, vh: int, layer: dict[str, Any], palette: dict[str, Any]) -> Image.Image:
    plate = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
    hy = int(round(oy + float(layer.get("y", 0.66)) * vh))
    hy = max(0, min(ph - 1, hy))
    c_top = hex_to_rgb(layer.get("color", "water_color"), palette)
    c_bot = hex_to_rgb("near_layer", palette)
    haze = float(layer.get("haze", 0.08))
    if haze > 0:
        c_top = blend_rgb(c_top, hex_to_rgb("haze_color", palette), haze)

    water_h = max(1, ph - hy)
    strip = Image.new("RGBA", (1, water_h))
    px = strip.load()
    for i in range(water_h):
        c = blend_rgb(c_top, c_bot, (i / max(1, water_h - 1)) * 0.75)
        px[0, i] = (c[0], c[1], c[2], 255)
    plate.paste(strip.resize((pw, water_h), Image.Resampling.BILINEAR), (0, hy))
    return plate


def render_architecture_plate(
    pw: int, ph: int, ox: int, oy: int, vw: int, vh: int,
    layer: dict[str, Any], palette: dict[str, Any], base_seed: int,
) -> Image.Image:
    plate = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
    d = ImageDraw.Draw(plate)
    variant = layer.get("variant", "temples")
    base_y = oy + float(layer.get("y", 0.68)) * vh
    sc = float(layer.get("scale", 1.0)) * (min(vw, vh) / 1080.0)
    haze = float(layer.get("haze", 0.10))
    col = with_haze(layer.get("color", "mid_layer"), palette, haze=haze, alpha=255)
    base_rgb = hex_to_rgb(layer.get("color", "mid_layer"), palette)
    near_rgb = hex_to_rgb("near_layer", palette)
    sun_rgb = hex_to_rgb("sun_color", palette)
    rim_col = blend_rgb(base_rgb, sun_rgb, 0.26) + (210,)
    accent = with_haze(layer.get("accent_color", "accent"), palette, haze=haze * 0.5, alpha=215)
    rng = random.Random(int(layer.get("seed", base_seed)) + 55)

    if variant == "temples":
        # Monumental 6-tier Nusantara temple with sunlit terrace rims, stupa rows,
        # central grand staircase, and tiered stone courtyard/hillside below base_y
        cx = ox + float(layer.get("x", 0.50)) * vw
        base_w = 660 * sc
        tiers = 6
        cur_y = base_y
        for t in range(tiers):
            tw = base_w * (1.0 - t * 0.13)
            th = (44 - t * 3) * sc
            tier_c = blend_rgb(base_rgb, near_rgb, 0.06 * (tiers - t)) + (255,)
            d.rectangle([cx - tw / 2, cur_y - th, cx + tw / 2, cur_y + 4], fill=tier_c)
            # Sunlit top rim highlight & carved niche accents
            d.rectangle([cx - tw / 2, cur_y - th, cx + tw / 2, cur_y - th + max(2, 4 * sc)], fill=rim_col)
            n_niches = max(3, 9 - t)
            for nk in range(n_niches):
                nx = (cx - tw * 0.42) + (tw * 0.84) * (nk / max(1, n_niches - 1))
                d.rectangle([nx - 5 * sc, cur_y - th * 0.65, nx + 5 * sc, cur_y - 4 * sc], fill=(near_rgb[0], near_rgb[1], near_rgb[2], 140))

            n_stupas = max(2, 7 - t)
            for k in range(n_stupas):
                sx = (cx - tw * 0.43) + (tw * 0.86) * (k / max(1, n_stupas - 1))
                sr = (13 - t * 1.1) * sc
                d.ellipse([sx - sr, cur_y - th - sr * 1.3, sx + sr, cur_y - th + sr * 0.4], fill=col)
                d.polygon([(sx - sr * 0.35, cur_y - th - sr * 1.2), (sx, cur_y - th - sr * 2.6), (sx + sr * 0.35, cur_y - th - sr * 1.2)], fill=col)
            cur_y -= th

        # Central grand bell stupa + spire + warm lantern glow
        sr = 68 * sc
        d.ellipse([cx - sr, cur_y - sr * 1.4, cx + sr, cur_y + sr * 0.3], fill=col)
        d.arc([cx - sr, cur_y - sr * 1.4, cx + sr, cur_y + sr * 0.3], 200, 340, fill=rim_col, width=max(2, int(4 * sc)))
        d.polygon([(cx - 18 * sc, cur_y - sr * 1.3), (cx, cur_y - sr * 3.0), (cx + 18 * sc, cur_y - sr * 1.3)], fill=col)

        # Tiered hillside terraces below base_y
        for si in range(4):
            sy = base_y + si * 78 * sc
            tc = blend_rgb(base_rgb, near_rgb, 0.22 * (si + 1)) + (255,)
            d.polygon([(0, sy + (si % 2) * 18 * sc), (cx, sy - 14 * sc), (pw, sy + 20 * sc), (pw, ph), (0, ph)], fill=tc)
            # Subtle terrace stone rim line
            d.line([(0, sy + (si % 2) * 18 * sc), (cx, sy - 14 * sc), (pw, sy + 20 * sc)], fill=rim_col, width=max(1, int(2 * sc)))

        # Central perspective stone staircase descending from temple to foreground
        stair_c = blend_rgb(near_rgb, base_rgb, 0.35) + (230,)
        d.polygon([(cx - 42 * sc, base_y - 210 * sc), (cx + 42 * sc, base_y - 210 * sc), (cx + 135 * sc, ph), (cx - 135 * sc, ph)], fill=stair_c)
        for st_y in range(int(base_y - 190 * sc), ph, max(12, int(26 * sc))):
            frac = max(0.0, (st_y - (base_y - 210 * sc)) / max(1.0, ph - (base_y - 210 * sc)))
            hw_s = (42 + frac * 93) * sc
            d.line([(cx - hw_s, st_y), (cx + hw_s, st_y)], fill=rim_col, width=max(1, int(2 * sc)))

    elif variant == "pyramids":
        cx = ox + float(layer.get("x", 0.50)) * vw
        lit_col = blend_rgb(col[:3], sun_rgb, 0.22) + (255,)
        specs = [(-270 * sc, 230 * sc, 165 * sc), (20 * sc, 390 * sc, 295 * sc), (320 * sc, 265 * sc, 200 * sc)]
        for dx, pw_p, ph_p in specs:
            px = cx + dx
            d.polygon([(px - pw_p / 2, base_y), (px, base_y - ph_p), (px + pw_p / 2, base_y)], fill=col)
            d.polygon([(px, base_y - ph_p), (px + pw_p * 0.12, base_y), (px + pw_p / 2, base_y)], fill=lit_col)
        # Layered desert dunes below base_y
        for di in range(3):
            dy = base_y + di * 85 * sc
            dc = blend_rgb(base_rgb, near_rgb, 0.26 * (di + 1)) + (255,)
            d.polygon([(0, dy + 16 * sc), (pw * 0.34, dy - 18 * sc), (pw * 0.72, dy + 22 * sc), (pw, dy - 10 * sc), (pw, ph), (0, ph)], fill=dc)

    elif variant == "ships":
        count = max(1, min(5, int(layer.get("count", 2))))
        for i in range(count):
            sx = ox + (0.28 + 0.44 * (i / max(1, count - 1) if count > 1 else 0.5)) * vw
            sy = base_y + (i % 2) * 18 * sc
            ssc = sc * (1.0 - 0.18 * (i % 2))
            hull_w = 240 * ssc
            hull_h = 44 * ssc
            hull = [
                (sx - hull_w * 0.55, sy - hull_h),
                (sx + hull_w * 0.58, sy - hull_h * 1.15),
                (sx + hull_w * 0.36, sy),
                (sx - hull_w * 0.40, sy),
            ]
            d.polygon(hull, fill=col)
            for mx, mh, sw_s in [(-hull_w * 0.14, 210 * ssc, 105 * ssc), (hull_w * 0.16, 165 * ssc, 82 * ssc)]:
                d.rectangle([sx + mx - 3 * ssc, sy - hull_h - mh, sx + mx + 3 * ssc, sy - hull_h], fill=col)
                sail = [
                    (sx + mx + 4 * ssc, sy - hull_h - mh * 0.94),
                    (sx + mx + sw_s, sy - hull_h - mh * 0.25),
                    (sx + mx + 4 * ssc, sy - hull_h - 14 * ssc),
                ]
                d.polygon(sail, fill=with_haze("text_muted", palette, haze=0.35, alpha=220))
            jib = [
                (sx + hull_w * 0.18, sy - hull_h - 150 * ssc),
                (sx + hull_w * 0.72, sy - hull_h * 1.15),
                (sx + hull_w * 0.22, sy - hull_h - 12 * ssc),
            ]
            d.polygon(jib, fill=with_haze("text_muted", palette, haze=0.40, alpha=190))
            d.ellipse([sx - hull_w * 0.48, sy - hull_h - 14 * ssc, sx - hull_w * 0.48 + 12 * ssc, sy - hull_h - 2 * ssc], fill=accent)

    elif variant == "skyline":
        x = 0.0
        while x < pw:
            # Step floor: a non-positive `scale` would make bw <= 0 and
            # this loop would never advance (defence in depth; the
            # validator also rejects scale <= 0).
            bw = max(8.0, rng.uniform(55, 135) * sc)
            bh = rng.uniform(110, 390) * sc
            d.rectangle([x, base_y - bh, x + bw - 4 * sc, ph], fill=col)
            win_w, win_h = max(4, int(8 * sc)), max(5, int(10 * sc))
            for wy in range(int(base_y - bh + 18 * sc), int(base_y - 16 * sc), max(12, int(24 * sc))):
                for wx in range(int(x + 10 * sc), int(x + bw - 14 * sc), max(10, int(18 * sc))):
                    if rng.random() < 0.28:
                        d.rectangle([wx, wy, wx + win_w, wy + win_h], fill=accent)
            x += bw

    elif variant == "fortress":
        d.rectangle([0, base_y - 95 * sc, pw, ph], fill=col)
        step = max(24, int(44 * sc))
        for bx in range(0, pw, step):
            d.rectangle([bx, base_y - 125 * sc, bx + step * 0.55, base_y - 94 * sc], fill=col)
        for tx in [ox + vw * 0.22, ox + vw * 0.78]:
            d.rectangle([tx - 55 * sc, base_y - 230 * sc, tx + 55 * sc, base_y], fill=col)
            d.polygon([(tx - 65 * sc, base_y - 230 * sc), (tx, base_y - 295 * sc), (tx + 65 * sc, base_y - 230 * sc)], fill=col)
        # Foreground bastion slope
        d.polygon([(0, base_y + 95 * sc), (pw * 0.5, base_y + 55 * sc), (pw, base_y + 105 * sc), (pw, ph), (0, ph)], fill=near_rgb + (255,))

    elif variant == "arches":
        d.rectangle([0, base_y - 170 * sc, pw, base_y - 120 * sc], fill=col)
        span = max(80, int(145 * sc))
        for ax in range(-span, pw + span, span):
            d.rectangle([ax, base_y - 130 * sc, ax + span * 0.24, ph], fill=col)
            d.pieslice([ax + span * 0.12, base_y - 140 * sc, ax + span * 1.12, base_y - 30 * sc], 180, 360, fill=col)
        d.rectangle([0, base_y, pw, ph], fill=col)

    return plate


def render_foreground_plate(
    pw: int, ph: int, ox: int, oy: int, vw: int, vh: int,
    layer: dict[str, Any], palette: dict[str, Any], base_seed: int,
) -> Image.Image:
    plate = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
    d = ImageDraw.Draw(plate)
    variant = layer.get("variant", "hills")
    col = with_haze(layer.get("color", "near_layer"), palette, haze=0.0, alpha=255)
    sc = float(layer.get("scale", 1.0)) * (min(vw, vh) / 1080.0)
    rng = random.Random(int(layer.get("seed", base_seed)) + 99)

    if variant == "hills":
        left_hill = [(0, ph), (0, oy + vh * 0.72), (ox + vw * 0.28, oy + vh * 0.80), (ox + vw * 0.56, ph)]
        right_hill = [(pw, ph), (pw, oy + vh * 0.69), (ox + vw * 0.72, oy + vh * 0.78), (ox + vw * 0.44, ph)]
        d.polygon(left_hill, fill=col)
        d.polygon(right_hill, fill=col)

    elif variant == "palms":
        for side, tx, lean in [(-1, ox + vw * 0.04, 110 * sc), (1, ox + vw * 0.96, -110 * sc)]:
            base_pt = (tx, ph)
            top_pt = (tx + lean, oy + vh * 0.24)
            ctrl = (tx + lean * 0.35, oy + vh * 0.62)
            pts = []
            for s in range(18):
                t = s / 17.0
                px = (1 - t) ** 2 * base_pt[0] + 2 * (1 - t) * t * ctrl[0] + t ** 2 * top_pt[0]
                py = (1 - t) ** 2 * base_pt[1] + 2 * (1 - t) * t * ctrl[1] + t ** 2 * top_pt[1]
                pts.append((px, py))
            d.line(pts, fill=col, width=max(10, int(24 * sc)), joint="curve")
            for ang_deg in (-160, -125, -80, -35, 10, 45, 145):
                ang = math.radians(ang_deg)
                flen = 220 * sc
                ex = top_pt[0] + math.cos(ang) * flen
                ey = top_pt[1] + math.sin(ang) * flen + 75 * sc
                mx = (top_pt[0] + ex) / 2.0
                my = (top_pt[1] + ey) / 2.0 - 45 * sc
                d.polygon([(top_pt[0], top_pt[1]), (mx, my), (ex, ey), (mx, my + 24 * sc)], fill=col)
        d.rectangle([0, int(oy + vh * 0.86), pw, ph], fill=col)

    elif variant == "pillars":
        pw_col = int(115 * sc)
        d.rectangle([0, 0, ox + pw_col, ph], fill=col)
        d.rectangle([ox + vw - pw_col, 0, pw, ph], fill=col)
        d.rectangle([0, int(oy + vh * 0.88), pw, ph], fill=col)

    elif variant == "archway":
        d.rectangle([0, 0, pw, int(oy + vh * 0.14)], fill=col)
        d.rectangle([0, 0, int(ox + vw * 0.08), ph], fill=col)
        d.rectangle([int(ox + vw * 0.92), 0, pw, ph], fill=col)
        d.rectangle([0, int(oy + vh * 0.88), pw, ph], fill=col)

    elif variant == "grass":
        gy = oy + vh * 0.86
        d.rectangle([0, int(gy), pw, ph], fill=col)
        for _ in range(95):
            gx = rng.uniform(0, pw)
            gh = rng.uniform(40, 145) * sc
            lean = rng.uniform(-35, 35) * sc
            d.polygon([(gx - 6 * sc, gy + 10), (gx + lean, gy - gh), (gx + 6 * sc, gy + 10)], fill=col)

    return plate


class LayerCutRenderer:
    """High-speed, tight-bbox cached 2.5D flat cinematic illustration & parallax renderer."""

    OVERSCAN = 1.32

    def __init__(self, storyboard: dict[str, Any], storyboard_dir: Path | None = None, proxy_scale: float = 1.0):
        self.sb = storyboard
        self.storyboard_dir = storyboard_dir or Path(".")
        self.proxy_scale = max(0.2, min(1.0, float(proxy_scale)))
        self.palettes = load_palettes()

        pal_name = storyboard.get("palette", "nusantara-gold")
        if pal_name not in self.palettes:
            raise ValueError(f"Unknown palette '{pal_name}'. Available: {sorted(self.palettes.keys())}")
        self.palette = dict(self.palettes[pal_name])
        if isinstance(storyboard.get("palette_overrides"), dict):
            self.palette.update(storyboard["palette_overrides"])

        raw_w = int(storyboard.get("width", 1080))
        raw_h = int(storyboard.get("height", 1920))
        self.width = max(128, int(round(raw_w * self.proxy_scale)) // 2 * 2)
        self.height = max(128, int(round(raw_h * self.proxy_scale)) // 2 * 2)
        self.scale = min(self.width, self.height) / 1080.0
        self.fps = max(1, int(storyboard.get("fps", 24)))
        self.seed = int(storyboard.get("seed", 42))
        self.vignette_strength = max(0.0, min(0.85, float(storyboard.get("vignette", 0.30))))
        self.letterbox = bool(storyboard.get("letterbox", False))

        self.scenes = storyboard.get("scenes", [])
        self.OVERSCAN = self._compute_overscan(self.scenes)
        self.plate_w = int(round(self.width * self.OVERSCAN))
        self.plate_h = int(round(self.height * self.OVERSCAN))
        self.pad_x = (self.plate_w - self.width) // 2
        self.pad_y = (self.plate_h - self.height) // 2

        self.scene_timings: list[tuple[float, float, dict[str, Any]]] = []
        cursor = 0.0
        for sc in self.scenes:
            dur = float(sc.get("duration", 4.0))
            self.scene_timings.append((cursor, cursor + dur, sc))
            cursor += dur
        self.total_duration = cursor
        self.total_frames = max(1, int(round(self.total_duration * self.fps)))

        # Tight-bbox cached plates: (cropped_img, bbox_x0, bbox_y0)
        self._plate_cache: dict[tuple[int, int], tuple[Image.Image, int, int] | None] = {}
        self._sprite_cache: dict[str, Image.Image] = {}
        self._ui_layout_cache: dict[tuple[int, int], dict[str, Any]] = {}
        self._ui_patch_cache: dict[tuple[int, int], Image.Image] = {}
        self._last_cached_scene: int = -1
        self._vignette_mask: Image.Image | None = None
        self._vignette_dark: Image.Image | None = None

    @staticmethod
    def _compute_overscan(scenes: list) -> float:
        """
        Size the overscan plate so the parallax viewport clamp in
        _composite_parallax_plate is never reached mid-scene: the plate
        margin must cover the largest camera offset (pan x depth, in canvas
        fractions) plus the crop growth of the strongest zoom-out. With a
        fixed 1.32 overscan, valid high-depth/pan combinations hit the clamp
        and layer motion froze abruptly; sizing the plate to the storyboard
        keeps the motion continuous.
        """
        worst = 0.0
        for sc in scenes if isinstance(scenes, list) else []:
            if not isinstance(sc, dict):
                continue
            cam = sc.get("camera") or {}
            if not isinstance(cam, dict):
                cam = {}
            pan = 0.0
            for key in ("pan_x", "pan_y"):
                rng = cam.get(key)
                if isinstance(rng, (list, tuple)):
                    for v in rng:
                        if isinstance(v, (int, float)):
                            pan = max(pan, abs(float(v)))
            zoom_min = 1.0
            zrng = cam.get("zoom")
            if isinstance(zrng, (list, tuple)):
                for v in zrng:
                    if isinstance(v, (int, float)):
                        zoom_min = min(zoom_min, float(v))
            for layer in sc.get("layers", []) if isinstance(sc.get("layers", []), list) else []:
                if not isinstance(layer, dict):
                    continue
                ltype = layer.get("type", "")
                try:
                    depth = float(layer.get("depth", DEFAULT_DEPTH.get(ltype, 0.50)))
                except (TypeError, ValueError):
                    depth = DEFAULT_DEPTH.get(ltype, 0.50)
                offset = pan * depth
                if zoom_min < 1.0:
                    layer_zoom_min = max(0.5, 1.0 + (zoom_min - 1.0) * (0.30 + 0.70 * depth))
                    offset += (1.0 / layer_zoom_min - 1.0) / 2.0
                worst = max(worst, offset)
        return max(1.32, min(2.60, 1.0 + 2.0 * worst + 0.04))

    def _evict_old_scene_caches(self, active_idx: int):
        if self._last_cached_scene == active_idx:
            return
        keep = {active_idx, active_idx - 1}
        self._plate_cache = {k: v for k, v in self._plate_cache.items() if k[0] in keep}
        self._ui_patch_cache = {k: v for k, v in self._ui_patch_cache.items() if k[0] in keep}
        self._last_cached_scene = active_idx

    def _get_vignette_assets(self) -> tuple[Image.Image, Image.Image]:
        if self._vignette_mask is None:
            vw, vh = max(32, self.width // 4), max(32, self.height // 4)
            mask = Image.new("L", (vw, vh), 0)
            d = ImageDraw.Draw(mask)
            px = max(3, int(vw * 0.06))
            py = max(3, int(vh * 0.06))
            d.ellipse([px, py, vw - px, vh - py], fill=255)
            mask = mask.filter(ImageFilter.GaussianBlur(radius=max(6, int(min(vw, vh) * 0.14))))
            mask = ImageChops.invert(mask).resize((self.width, self.height), Image.Resampling.BILINEAR)
            alpha_scale = self.vignette_strength * 0.72
            self._vignette_mask = mask.point(lambda a: int(a * alpha_scale))
            self._vignette_dark = Image.new("RGB", (self.width, self.height), (6, 8, 12))
        return self._vignette_dark, self._vignette_mask  # type: ignore

    def _get_scene_palette(self, scene: dict[str, Any]) -> dict[str, Any]:
        if scene.get("palette") and scene["palette"] in self.palettes:
            return dict(self.palettes[scene["palette"]])
        return self.palette

    def _load_sprite(self, rel_path: str) -> Image.Image | None:
        if rel_path in self._sprite_cache:
            return self._sprite_cache[rel_path]
        p = Path(rel_path)
        if not p.is_absolute():
            p = self.storyboard_dir / rel_path
        if p.exists():
            im = Image.open(p).convert("RGBA")
            self._sprite_cache[rel_path] = im
            return im
        return None

    def _get_world_plate_bbox(
        self,
        scene_idx: int,
        layer_idx: int,
        layer: dict[str, Any],
        palette: dict[str, Any],
    ) -> tuple[Image.Image, int, int] | None:
        """Build & cache tight-cropped world plate: (cropped_img, plate_x0, plate_y0)."""
        key = (scene_idx, layer_idx)
        if key in self._plate_cache:
            return self._plate_cache[key]

        ltype = layer.get("type", "")
        pw, ph = self.plate_w, self.plate_h
        ox, oy = self.pad_x, self.pad_y
        vw, vh = self.width, self.height
        lseed = self.seed + scene_idx * 1009 + layer_idx * 97

        plate: Image.Image | None = None
        if ltype == "sky_gradient":
            # Sky is full-canvas RGB — store directly at viewport size (depth=0)
            sky_rgb = render_sky_plate(vw, vh, layer, palette)
            entry = (sky_rgb, ox, oy)
            self._plate_cache[key] = entry
            return entry
        elif ltype == "celestial":
            plate = render_celestial_plate(pw, ph, ox, oy, vw, vh, layer, palette)
        elif ltype == "mountains":
            plate = render_mountains_plate(pw, ph, ox, oy, vw, vh, layer, palette, lseed)
        elif ltype == "ocean":
            plate = render_ocean_plate(pw, ph, ox, oy, vw, vh, layer, palette)
        elif ltype == "architecture":
            plate = render_architecture_plate(pw, ph, ox, oy, vw, vh, layer, palette, lseed)
        elif ltype == "foreground_frame":
            plate = render_foreground_plate(pw, ph, ox, oy, vw, vh, layer, palette, lseed)
        elif ltype == "image_layer":
            src = layer.get("src", "")
            im = self._load_sprite(src) if src else None
            if im is not None:
                target_w = max(16, int(round(float(layer.get("w", 0.50)) * vw)))
                target_h = max(16, int(round(im.height * (target_w / max(1, im.width)))))
                im = im.resize((target_w, target_h), Image.Resampling.LANCZOS)
                haze = float(layer.get("haze", 0.0))
                if haze > 0.0:
                    fog = hex_to_rgb("haze_color", palette)
                    fog_img = Image.new("RGBA", im.size, (fog[0], fog[1], fog[2], int(255 * min(0.65, haze))))
                    fog_img.putalpha(ImageChops.multiply(fog_img.split()[3], im.split()[3]))
                    im = Image.alpha_composite(im, fog_img)
                anchor = layer.get("anchor", DEFAULT_ANCHOR["image_layer"])
                cx, cy = resolve_anchor_center(ox + float(layer.get("x", 0.50)) * vw,
                                               oy + float(layer.get("y", 0.55)) * vh,
                                               target_w, target_h, anchor)
                entry = (im, int(round(cx - target_w / 2)), int(round(cy - target_h / 2)))
                self._plate_cache[key] = entry
                return entry

        if plate is None:
            self._plate_cache[key] = None
            return None

        bbox = plate.getbbox()
        if bbox is None:
            self._plate_cache[key] = None
            return None
        cropped = plate.crop(bbox)
        entry = (cropped, bbox[0], bbox[1])
        self._plate_cache[key] = entry
        return entry

    def _composite_parallax_plate(
        self,
        canvas_rgb: Image.Image,
        plate_entry: tuple[Image.Image, int, int],
        cam_x: float,
        cam_y: float,
        cam_zoom: float,
        depth: float,
        extra_dy_px: float = 0.0,
    ):
        """
        Composite ONLY the visible intersection of a tight-cropped overscan plate
        directly onto the RGB canvas — skipping all empty transparent regions!
        """
        patch, px0, py0 = plate_entry
        pw, ph = patch.size
        px1, py1 = px0 + pw, py0 + ph

        layer_zoom = max(0.75, 1.0 + (cam_zoom - 1.0) * (0.30 + 0.70 * depth))
        crop_w = self.width / layer_zoom
        crop_h = self.height / layer_zoom

        cx = self.plate_w / 2.0 + cam_x * depth * self.width
        cy = self.plate_h / 2.0 + cam_y * depth * self.height - extra_dy_px

        vx0 = max(0.0, min(self.plate_w - crop_w, cx - crop_w / 2.0))
        vy0 = max(0.0, min(self.plate_h - crop_h, cy - crop_h / 2.0))
        vx1 = vx0 + crop_w
        vy1 = vy0 + crop_h

        # Intersect viewport [vx0..vx1, vy0..vy1] with non-empty plate bbox [px0..px1, py0..py1]
        ix0 = max(vx0, float(px0))
        iy0 = max(vy0, float(py0))
        ix1 = min(vx1, float(px1))
        iy1 = min(vy1, float(py1))
        if ix1 <= ix0 or iy1 <= iy0:
            return

        # Crop source region inside tight patch
        sx0 = max(0, int(math.floor(ix0 - px0)))
        sy0 = max(0, int(math.floor(iy0 - py0)))
        sx1 = min(pw, int(math.ceil(ix1 - px0)))
        sy1 = min(ph, int(math.ceil(iy1 - py0)))
        if sx1 <= sx0 or sy1 <= sy0:
            return

        sub = patch.crop((sx0, sy0, sx1, sy1))
        dst_x = int(round((px0 + sx0 - vx0) * layer_zoom))
        dst_y = int(round((py0 + sy0 - vy0) * layer_zoom))
        dst_w = max(1, int(round((sx1 - sx0) * layer_zoom)))
        dst_h = max(1, int(round((sy1 - sy0) * layer_zoom)))

        if abs(dst_w - sub.width) > 1 or abs(dst_h - sub.height) > 1:
            sub = sub.resize((dst_w, dst_h), Image.Resampling.BILINEAR)

        if sub.mode == "RGBA":
            canvas_rgb.paste(sub, (dst_x, dst_y), sub)
        else:
            canvas_rgb.paste(sub, (dst_x, dst_y))

    def _draw_actor_layer(
        self,
        canvas_rgb: Image.Image,
        layer: dict[str, Any],
        palette: dict[str, Any],
        cam_x: float,
        cam_y: float,
        cam_zoom: float,
        local_t: float,
        scene_dur: float,
    ):
        """Render an animated 2.5D character silhouette or external PNG sprite sequence."""
        start = float(layer.get("start", 0.0))
        end = float(layer["end"]) if layer.get("end") is not None else scene_dur
        if local_t < start or local_t > end:
            return

        depth = float(layer.get("depth", 0.88))
        motion = layer.get("motion", "walk_right")
        speed = float(layer.get("speed", 0.035))
        u = (local_t - start) / max(0.1, end - start)
        layer_zoom = max(0.75, 1.0 + (cam_zoom - 1.0) * (0.30 + 0.70 * depth))
        asc = float(layer.get("scale", 1.0)) * self.scale * layer_zoom

        bx = float(layer.get("x", 0.36)) * self.width
        by = float(layer.get("y", 0.72)) * self.height
        # Apply 2.5D camera offset around screen center
        px_base = self.width / 2.0 + (bx - self.width / 2.0 - cam_x * depth * self.width) * layer_zoom
        py_base = self.height / 2.0 + (by - self.height / 2.0 - cam_y * depth * self.height) * layer_zoom

        dx = 0.0
        bob = 0.0
        stride = 0.0
        facing = 1.0
        if motion == "walk_right":
            dx = (u - 0.5) * speed * 2.0 * self.width * layer_zoom
            bob = abs(math.sin(local_t * 6.0)) * (-5.5 * asc)
            stride = math.sin(local_t * 6.0) * (16.0 * asc)
        elif motion == "walk_left":
            facing = -1.0
            dx = (0.5 - u) * speed * 2.0 * self.width * layer_zoom
            bob = abs(math.sin(local_t * 6.0)) * (-5.5 * asc)
            stride = math.sin(local_t * 6.0) * (16.0 * asc)
        elif motion == "ride_right":
            dx = (u - 0.5) * speed * 3.0 * self.width * layer_zoom
            bob = math.sin(local_t * 8.0) * (4.0 * asc)
        elif motion == "stand_breathe":
            bob = math.sin(local_t * 2.4) * (2.0 * asc)

        cx = px_base + dx
        cy = py_base + bob

        # External PNG sprite or sprite sequence mode
        sprites = layer.get("sprites")
        src = layer.get("src")
        sprite_img = None
        if isinstance(sprites, list) and sprites:
            sprite_fps = float(layer.get("sprite_fps", 6.0))
            sidx = int(local_t * sprite_fps) % len(sprites)
            sprite_img = self._load_sprite(str(sprites[sidx]))
        elif src:
            sprite_img = self._load_sprite(str(src))

        if sprite_img is not None:
            # Sprite size: `w` (canvas-width ratio) x `scale` x camera zoom.
            tw = max(12, int(round(float(layer.get("w", 0.22)) * float(layer.get("scale", 1.0)) * self.width * layer_zoom)))
            th = max(12, int(round(sprite_img.height * (tw / max(1, sprite_img.width)))))
            sp = sprite_img.resize((tw, th), Image.Resampling.BILINEAR)
            if facing < 0:
                sp = sp.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            haze = float(layer.get("haze", 0.0))
            if haze > 0.0:
                fog = hex_to_rgb("haze_color", palette)
                fog_img = Image.new("RGBA", sp.size, (fog[0], fog[1], fog[2], int(255 * min(0.65, haze))))
                fog_img.putalpha(ImageChops.multiply(fog_img.split()[3], sp.split()[3]))
                sp = Image.alpha_composite(sp, fog_img)
            anchor = layer.get("anchor", DEFAULT_ANCHOR["actor_layer"])
            if anchor == "top-left":
                # (x, y) is the sprite's top-left corner
                paste_x, paste_y = int(round(cx)), int(round(cy))
            else:
                # "center": (x, y) is the ground point at the sprite's
                # horizontal centre (feet on the ground line)
                paste_x, paste_y = int(round(cx - tw / 2)), int(round(cy - th))
            canvas_rgb.paste(sp, (paste_x, paste_y), sp)
            return

        # Built-in procedural flat-cinematic silhouette actor drawn directly via RGBA draw on RGB canvas
        variant = layer.get("variant", "traveler")
        if layer.get("anchor", DEFAULT_ANCHOR["actor_layer"]) == "top-left":
            # (x, y) refers to the top-left of the figure's bounding box
            # (figure is ~48 units wide and ~134 units tall at scale 1.0)
            cx += 24 * asc
            cy += 134 * asc
        haze = float(layer.get("haze", 0.0))
        fill = with_haze(layer.get("color", "near_layer"), palette, haze=haze, alpha=255)
        acc = with_haze(layer.get("accent_color", "accent"), palette, haze=haze * 0.5, alpha=235)
        d = ImageDraw.Draw(canvas_rgb, "RGBA")

        offsets = [(-48, 0, 0.85), (0, -4, 1.0), (46, 2, 0.90)] if variant == "crowd" else [(0, 0, 1.0)]
        for ox_u, oy_u, s_m in offsets:
            s = asc * s_m
            px = cx + ox_u * asc
            py = cy + oy_u * asc
            # Subtle ground contact shadow
            d.ellipse([px - 24 * s, py - 5 * s, px + 24 * s, py + 7 * s], fill=(4, 6, 10, 95))
            # Animated legs
            d.line([(px - 4 * s, py - 44 * s), (px - 10 * s - stride * 0.6, py)], fill=fill, width=max(2, int(9 * s)))
            d.line([(px + 4 * s, py - 44 * s), (px + 10 * s + stride * 0.6, py)], fill=fill, width=max(2, int(9 * s)))
            # Cloak / torso silhouette
            w_bot = 23 if variant in ("traveler", "scholar") else 16
            d.polygon([(px - 14 * s, py - 96 * s), (px + 14 * s, py - 96 * s), (px + w_bot * s, py - 38 * s), (px - w_bot * s, py - 38 * s)], fill=fill)
            # Head
            d.ellipse([px - 13 * s, py - 125 * s, px + 13 * s, py - 99 * s], fill=fill)

            if variant == "traveler":
                # Conical woven hat + staff + warm lantern glow
                d.polygon([(px - 24 * s, py - 118 * s), (px, py - 134 * s), (px + 24 * s, py - 118 * s)], fill=fill)
                d.line([(px + 20 * facing * s, py - 122 * s), (px + 28 * facing * s, py)], fill=fill, width=max(2, int(4.5 * s)))
                lx, ly = px + 24 * facing * s, py - 92 * s
                d.ellipse([lx - 14 * s, ly - 14 * s, lx + 14 * s, ly + 14 * s], fill=(acc[0], acc[1], acc[2], 65))
                d.ellipse([lx - 6 * s, ly - 6 * s, lx + 6 * s, ly + 6 * s], fill=acc)
            elif variant == "scholar":
                d.rounded_rectangle([px + 10 * facing * s - 9 * s, py - 84 * s, px + 10 * facing * s + 9 * s, py - 76 * s], radius=2, fill=acc)
            elif variant == "sailor":
                d.line([(px - 16 * s, py - 72 * s), (px + 34 * facing * s, py - 104 * s)], fill=fill, width=max(2, int(5 * s)))
            elif variant == "rider":
                mount = [(px - 44 * s, py - 24 * s), (px + 36 * s, py - 28 * s), (px + 54 * s, py - 58 * s), (px + 38 * s, py - 46 * s), (px + 26 * s, py), (px - 36 * s, py)]
                d.polygon(mount, fill=fill)

    def _draw_ocean_shimmer(
        self,
        canvas_rgb: Image.Image,
        layer: dict[str, Any],
        palette: dict[str, Any],
        cam_x: float,
        cam_y: float,
        local_t: float,
        seed: int,
    ):
        if not layer.get("waves", True):
            return
        depth = float(layer.get("depth", 0.50))
        hy = float(layer.get("y", 0.66)) * self.height - cam_y * depth * self.height
        if hy >= self.height:
            return
        sh_col = hex_to_rgb(layer.get("shimmer_color", "water_shimmer"), palette)
        d = ImageDraw.Draw(canvas_rgb, "RGBA")
        rng = random.Random(seed + 77)
        sun_x = float(layer.get("shimmer_x", 0.50)) * self.width - cam_x * depth * self.width * 0.5
        for i in range(18):
            frac = i / 17.0
            wy = hy + 10 * self.scale + frac * (self.height - hy) * 0.78
            base_w = (45 + frac * 170) * self.scale
            wobble = math.sin(local_t * (2.2 + (i % 4) * 0.5) + i * 1.3) * (18 * self.scale)
            wx = sun_x + wobble + rng.uniform(-35, 35) * self.scale * frac
            alpha = int(round((145 - frac * 90) * (0.7 + 0.3 * math.sin(local_t * 3.0 + i))))
            h_bar = max(2, int(round((2.5 + frac * 4.0) * self.scale)))
            d.rounded_rectangle([wx - base_w / 2, wy, wx + base_w / 2, wy + h_bar], radius=h_bar, fill=(sh_col[0], sh_col[1], sh_col[2], max(15, alpha)))

    def _draw_particles(
        self,
        canvas_rgb: Image.Image,
        layer: dict[str, Any],
        palette: dict[str, Any],
        cam_x: float,
        cam_y: float,
        local_t: float,
        seed: int,
    ):
        variant = layer.get("variant", "dust")
        count = max(5, min(140, int(layer.get("count", 36))))
        depth = float(layer.get("depth", 0.95))
        speed = float(layer.get("speed", 1.0))
        col_spec = layer.get("color", "sun_color" if variant in ("dust", "stars") else ("accent_alt" if variant == "embers" else "text_primary"))
        rgb = hex_to_rgb(col_spec, palette)

        d = ImageDraw.Draw(canvas_rgb, "RGBA")
        rng = random.Random(seed + 881)

        for i in range(count):
            bx = rng.uniform(0.0, 1.0)
            by = rng.uniform(0.0, 1.0)
            sz = rng.uniform(2.0, 6.5) * self.scale
            phase = rng.uniform(0.0, math.pi * 2)

            if variant == "stars":
                if by > 0.58:
                    continue
                px = ((bx - cam_x * depth * 0.12) % 1.0) * self.width
                py = ((by - cam_y * depth * 0.12) % 0.62) * self.height
                twinkle = 0.45 + 0.55 * math.sin(local_t * (1.8 + (i % 5) * 0.4) + phase)
                r = max(1.0, sz * 0.48)
                d.ellipse([px - r, py - r, px + r, py + r], fill=(rgb[0], rgb[1], rgb[2], int(235 * twinkle)))
            elif variant == "embers":
                px = ((bx + math.sin(local_t * 1.4 + phase) * 0.03 - cam_x * depth * 0.5) % 1.0) * self.width
                py = ((by - local_t * 0.12 * speed - cam_y * depth * 0.5) % 1.0) * self.height
                alpha = int(170 + 75 * math.sin(local_t * 5.0 + phase))
                d.ellipse([px - sz, py - sz, px + sz, py + sz], fill=(rgb[0], rgb[1], rgb[2], alpha))
            elif variant == "rain":
                px = ((bx - local_t * 0.08 * speed - cam_x * depth * 0.4) % 1.0) * self.width
                py = ((by + local_t * 0.65 * speed - cam_y * depth * 0.4) % 1.0) * self.height
                d.line([(px, py), (px - 6 * self.scale, py + 26 * self.scale)], fill=(rgb[0], rgb[1], rgb[2], 120), width=max(1, int(2 * self.scale)))
            elif variant == "birds":
                if by > 0.48:
                    continue
                px = ((bx + local_t * 0.055 * speed - cam_x * depth * 0.35) % 1.15 - 0.07) * self.width
                py = (by + math.sin(local_t * 1.8 + phase) * 0.015 - cam_y * depth * 0.35) * self.height
                wing = math.sin(local_t * 7.5 + phase) * (6.5 * self.scale)
                span = (12 + (i % 3) * 4) * self.scale
                bird_c = hex_to_rgb("near_layer", palette) + (210,)
                d.line([(px - span, py - wing), (px, py), (px + span, py - wing)], fill=bird_c, width=max(2, int(2.6 * self.scale)))
            elif variant == "snow":
                px = ((bx + math.sin(local_t * 1.1 + phase) * 0.04 - cam_x * depth * 0.45) % 1.0) * self.width
                py = ((by + local_t * 0.09 * speed - cam_y * depth * 0.45) % 1.0) * self.height
                d.ellipse([px - sz, py - sz, px + sz, py + sz], fill=(rgb[0], rgb[1], rgb[2], 175))
            else:
                px = ((bx + local_t * 0.018 * speed + math.sin(local_t * 0.8 + phase) * 0.02 - cam_x * depth * 0.5) % 1.0) * self.width
                py = ((by - local_t * 0.015 * speed - cam_y * depth * 0.5) % 1.0) * self.height
                alpha = int(75 + 65 * math.sin(local_t * 1.6 + phase))
                d.ellipse([px - sz, py - sz, px + sz, py + sz], fill=(rgb[0], rgb[1], rgb[2], alpha))

    def _compute_ui_motion(self, layer: dict[str, Any], local_t: float, scene_dur: float) -> tuple[float, float, float, float]:
        """Return (dx_px, dy_px, opacity, scale) for a UI layer at local_t."""
        start = float(layer.get("start", 0.0))
        end = float(layer["end"]) if layer.get("end") is not None else scene_dur
        if local_t < start or local_t > end:
            return (0.0, 0.0, 0.0, 1.0)

        dx, dy, op, scale_v = 0.0, 0.0, 1.0, 1.0
        enter = layer.get("enter", "slide_up")
        edur = max(0.05, float(layer.get("enter_duration", 0.40)))
        if enter != "none" and local_t < start + edur:
            p = apply_easing((local_t - start) / edur, "ease_out")
            op *= p
            if enter == "slide_up":
                dy += (1.0 - p) * 42 * self.scale
            elif enter == "slide_left":
                dx += (1.0 - p) * 65 * self.scale
            elif enter == "slide_right":
                dx -= (1.0 - p) * 65 * self.scale
            elif enter == "pop":
                # Pop: grow from 55% to full size while fading in
                scale_v = 0.55 + 0.45 * p

        exit_m = layer.get("exit", "none")
        xdur = max(0.05, float(layer.get("exit_duration", 0.30)))
        if exit_m != "none" and local_t > end - xdur:
            q = apply_easing((local_t - (end - xdur)) / xdur, "ease_in")
            op *= (1.0 - q)
            if exit_m == "slide_down":
                dy += q * 38 * self.scale
            elif exit_m == "slide_left":
                dx -= q * 65 * self.scale
            elif exit_m == "slide_right":
                dx += q * 65 * self.scale

        return (dx, dy, max(0.0, min(1.0, op)), scale_v)

    def _compute_world_motion(self, layer: dict[str, Any], local_t: float, scene_dur: float) -> tuple[float, float, float, float]:
        """
        Return (dx_px, dy_px, opacity, scale) for a world layer's enter/exit
        window (used by image_layer). No animation unless the layer declares
        `enter`/`exit`; `start`/`end` bound the visible window.
        """
        start = float(layer.get("start", 0.0))
        end = float(layer["end"]) if layer.get("end") is not None else scene_dur
        if local_t < start or local_t > end:
            return (0.0, 0.0, 0.0, 1.0)

        dx, dy, op, scale_v = 0.0, 0.0, 1.0, 1.0
        enter = layer.get("enter", "none")
        edur = max(0.05, float(layer.get("enter_duration", 0.40)))
        if enter != "none" and local_t < start + edur:
            p = apply_easing((local_t - start) / edur, "ease_out")
            op *= p
            if enter == "slide_up":
                dy += (1.0 - p) * 42 * self.scale
            elif enter == "slide_left":
                dx += (1.0 - p) * 65 * self.scale
            elif enter == "slide_right":
                dx -= (1.0 - p) * 65 * self.scale
            elif enter == "pop":
                scale_v = 0.55 + 0.45 * p

        exit_m = layer.get("exit", "none")
        xdur = max(0.05, float(layer.get("exit_duration", 0.30)))
        if exit_m != "none" and local_t > end - xdur:
            q = apply_easing((local_t - (end - xdur)) / xdur, "ease_in")
            op *= (1.0 - q)
            if exit_m == "slide_down":
                dy += q * 38 * self.scale
            elif exit_m == "slide_left":
                dx -= q * 65 * self.scale
            elif exit_m == "slide_right":
                dx += q * 65 * self.scale

        return (dx, dy, max(0.0, min(1.0, op)), scale_v)

    def _get_ui_patch(self, scene_idx: int, layer_idx: int, layer: dict[str, Any], palette: dict[str, Any]) -> tuple[Image.Image, dict[str, Any]]:
        """Render & cache a tight RGBA patch for a UI layer once per scene."""
        lkey = (scene_idx, layer_idx)
        if lkey not in self._ui_layout_cache:
            self._ui_layout_cache[lkey] = measure_ui_layer_layout(layer, self.width, self.height)
        lay = self._ui_layout_cache[lkey]
        if lkey in self._ui_patch_cache:
            return self._ui_patch_cache[lkey], lay

        ltype = layer.get("type", "")
        bw, bh = int(math.ceil(lay["box_w"])), int(math.ceil(lay["box_h"]))
        patch = Image.new("RGBA", (max(4, bw), max(4, bh)), (0, 0, 0, 0))
        d = ImageDraw.Draw(patch)

        txt_p = hex_to_rgb(layer.get("text_color", "text_primary"), palette)
        txt_m = hex_to_rgb("text_muted", palette)
        acc = hex_to_rgb(layer.get("accent_color", "accent"), palette)
        pbg = hex_to_rgb(layer.get("panel_bg", "panel_bg"), palette)
        cx_l = bw / 2.0

        if ltype == "title_card":
            if layer.get("backdrop", True):
                d.rounded_rectangle([0, 0, bw, bh], radius=max(8, int(14 * self.scale)), fill=(pbg[0], pbg[1], pbg[2], 155))
            cur_y = max(14, int(round(24 * self.scale)))
            gap = max(8, int(round(16 * self.scale)))

            if layer.get("kicker"):
                ktxt = str(layer["kicker"]).upper()
                kb = d.textbbox((0, 0), ktxt, font=lay["k_font"])
                d.text((cx_l - (kb[2] - kb[0]) / 2.0, cur_y), ktxt, font=lay["k_font"], fill=acc + (255,))
                cur_y += (kb[3] - kb[1]) + gap

            for ln in lay["t_lines"]:
                bb = d.textbbox((0, 0), ln, font=lay["t_font"])
                tw = bb[2] - bb[0]
                d.text((cx_l - tw / 2.0 + 2 * self.scale, cur_y + 3 * self.scale), ln, font=lay["t_font"], fill=(0, 0, 0, 150))
                d.text((cx_l - tw / 2.0, cur_y), ln, font=lay["t_font"], fill=txt_p + (255,))
                cur_y += lay["t_lh"]

            rule_w = min(bw * 0.42, 180 * self.scale)
            ry = cur_y + max(4, int(8 * self.scale))
            d.rectangle([cx_l - rule_w / 2.0, ry, cx_l + rule_w / 2.0, ry + max(3, int(4 * self.scale))], fill=acc + (235,))
            cur_y = ry + max(10, int(14 * self.scale))

            for ln in lay["s_lines"]:
                bb = d.textbbox((0, 0), ln, font=lay["s_font"])
                d.text((cx_l - (bb[2] - bb[0]) / 2.0, cur_y), ln, font=lay["s_font"], fill=txt_m + (240,))
                cur_y += lay["s_lh"]

        elif ltype == "lower_third":
            bar_w = max(6, int(round(10 * self.scale)))
            d.rounded_rectangle([0, 0, bw, bh], radius=max(6, int(10 * self.scale)), fill=(pbg[0], pbg[1], pbg[2], 205))
            d.rectangle([0, 0, bar_w, bh], fill=acc + (255,))
            tx = bar_w + lay["pad_in"] * 0.85
            d.text((tx, bh * 0.20), str(layer.get("title", "")), font=lay["t_font"], fill=txt_p + (255,))
            if layer.get("subtitle"):
                d.text((tx, bh * 0.58), str(layer["subtitle"]).upper(), font=lay["s_font"], fill=acc + (240,))

        elif ltype == "stat_callout":
            d.rounded_rectangle([0, 0, bw, bh], radius=max(10, int(16 * self.scale)), fill=(pbg[0], pbg[1], pbg[2], 185), outline=acc + (190,), width=max(2, int(3 * self.scale)))
            vtxt = str(layer.get("value", "100%"))
            vb = d.textbbox((0, 0), vtxt, font=lay["v_font"])
            vy = lay["pad_y"] - vb[1]
            d.text((cx_l - (vb[2] - vb[0]) / 2.0, vy), vtxt, font=lay["v_font"], fill=acc + (255,))
            if layer.get("label"):
                ltxt = str(layer["label"]).upper()
                lb = d.textbbox((0, 0), ltxt, font=lay["l_font"])
                ly = lay["pad_y"] + (vb[3] - vb[1]) + max(10, int(round(16 * self.scale)))
                d.text((cx_l - (lb[2] - lb[0]) / 2.0, ly), ltxt, font=lay["l_font"], fill=txt_p + (245,))

        elif ltype == "caption_bar":
            d.rounded_rectangle([0, 0, bw, bh], radius=max(10, int(14 * self.scale)), fill=(pbg[0], pbg[1], pbg[2], 195))
            d.rectangle([bw * 0.35, 0, bw * 0.65, max(3, int(4 * self.scale))], fill=acc + (225,))
            total_th = len(lay["lines"]) * lay["lh"]
            cur_y = (bh - total_th) / 2.0
            for ln in lay["lines"]:
                bb = d.textbbox((0, 0), ln, font=lay["c_font"])
                d.text((cx_l - (bb[2] - bb[0]) / 2.0, cur_y), ln, font=lay["c_font"], fill=txt_p + (255,))
                cur_y += lay["lh"]

        self._ui_patch_cache[lkey] = patch
        return patch, lay

    def _draw_ui_layer(self, canvas_rgb: Image.Image, scene_idx: int, layer_idx: int, layer: dict[str, Any], palette: dict[str, Any], local_t: float, scene_dur: float):
        dx, dy, op, scale_v = self._compute_ui_motion(layer, local_t, scene_dur)
        if op <= 0.02:
            return

        patch, lay = self._get_ui_patch(scene_idx, layer_idx, layer, palette)
        if abs(scale_v - 1.0) > 0.001:
            nw = max(4, int(round(patch.width * scale_v)))
            nh = max(4, int(round(patch.height * scale_v)))
            patch = patch.resize((nw, nh), Image.Resampling.BILINEAR)
        x0 = int(round(lay["cx"] - patch.width / 2.0 + dx))
        y0 = int(round(lay["cy"] - patch.height / 2.0 + dy))

        if op >= 0.995:
            canvas_rgb.paste(patch, (x0, y0), patch)
        else:
            mask = patch.split()[3].point(lambda a: int(a * op))
            canvas_rgb.paste(patch, (x0, y0), mask)

    def _render_scene_frame(self, scene_idx: int, scene: dict[str, Any], local_t: float) -> Image.Image:
        palette = self._get_scene_palette(scene)
        dur = max(0.05, float(scene.get("duration", 4.0)))
        cam = scene.get("camera") or {}
        easing = cam.get("easing", "ease_in_out")
        u = apply_easing(local_t / dur, easing)

        px_rng = cam.get("pan_x", [0.0, 0.0])
        py_rng = cam.get("pan_y", [0.0, 0.0])
        zm_rng = cam.get("zoom", [1.0, 1.06])
        cam_x = float(px_rng[0]) + (float(px_rng[1]) - float(px_rng[0])) * u
        cam_y = float(py_rng[0]) + (float(py_rng[1]) - float(py_rng[0])) * u
        cam_zoom = float(zm_rng[0]) + (float(zm_rng[1]) - float(zm_rng[0])) * u

        canvas = Image.new("RGB", (self.width, self.height), hex_to_rgb("sky_top", palette))
        layers = scene.get("layers") or []

        for li, layer in enumerate(layers):
            ltype = layer.get("type", "")
            if ltype not in WORLD_LAYERS:
                continue
            if ltype == "particles":
                self._draw_particles(canvas, layer, palette, cam_x, cam_y, local_t, self.seed + scene_idx * 997 + li * 41)
                continue
            if ltype == "actor_layer":
                self._draw_actor_layer(canvas, layer, palette, cam_x, cam_y, cam_zoom, local_t, dur)
                continue
            if ltype == "sky_gradient":
                sky_entry = self._get_world_plate_bbox(scene_idx, li, layer, palette)
                if sky_entry is not None:
                    canvas.paste(sky_entry[0], (0, 0))
                continue

            plate_entry = self._get_world_plate_bbox(scene_idx, li, layer, palette)
            if plate_entry is not None:
                depth = float(layer.get("depth", DEFAULT_DEPTH.get(ltype, 0.50)))
                bob_px = 0.0
                if ltype == "architecture" and (layer.get("variant") == "ships" or layer.get("bob")):
                    bob_px = math.sin(local_t * 2.2 + li) * (6.0 * self.scale)
                if ltype == "image_layer":
                    # image_layer honours start/end + enter/exit animations
                    m_dx, m_dy, m_op, m_scale = self._compute_world_motion(layer, local_t, dur)
                    if m_op <= 0.02:
                        continue
                    if m_op < 0.995 or abs(m_scale - 1.0) > 0.001 or m_dx or m_dy:
                        img0, ex0, ey0 = plate_entry
                        img1 = img0
                        if abs(m_scale - 1.0) > 0.001:
                            nw = max(4, int(round(img0.width * m_scale)))
                            nh = max(4, int(round(img0.height * m_scale)))
                            img1 = img0.resize((nw, nh), Image.Resampling.BILINEAR)
                            ex0 = int(round(ex0 + img0.width / 2.0 - nw / 2.0))
                            ey0 = int(round(ey0 + img0.height / 2.0 - nh / 2.0))
                        if m_op < 0.995:
                            if img1 is img0:
                                img1 = img0.copy()
                            if img1.mode != "RGBA":
                                img1 = img1.convert("RGBA")
                            img1.putalpha(img1.split()[3].point(lambda a: int(a * m_op)))
                        lz = max(0.75, 1.0 + (cam_zoom - 1.0) * (0.30 + 0.70 * depth))
                        plate_entry = (img1, int(round(ex0 + m_dx / lz)), int(round(ey0 + m_dy / lz)))
                self._composite_parallax_plate(canvas, plate_entry, cam_x, cam_y, cam_zoom, depth, extra_dy_px=bob_px)
                if ltype == "ocean":
                    self._draw_ocean_shimmer(canvas, layer, palette, cam_x, cam_y, local_t, self.seed + scene_idx * 313 + li)

        if self.vignette_strength > 0.0:
            v_dark, v_mask = self._get_vignette_assets()
            canvas.paste(v_dark, (0, 0), v_mask)

        for li, layer in enumerate(layers):
            if layer.get("type") in UI_LAYERS:
                self._draw_ui_layer(canvas, scene_idx, li, layer, palette, local_t, dur)

        if self.letterbox:
            bar_h = max(8, int(round(self.height * 0.075)))
            d = ImageDraw.Draw(canvas)
            d.rectangle([0, 0, self.width, bar_h], fill=(4, 5, 8))
            d.rectangle([0, self.height - bar_h, self.width, self.height], fill=(4, 5, 8))

        return canvas

    def _draw_safezone_overlay(self, canvas_rgb: Image.Image):
        d = ImageDraw.Draw(canvas_rgb, "RGBA")
        if self.height > self.width:
            sb = SAFEZONE_9_16
            sx1, sy1 = int(sb["x1"] * self.width), int(sb["y1"] * self.height)
            sx2, sy2 = int(sb["x2"] * self.width), int(sb["y2"] * self.height)
            d.rectangle([0, 0, self.width, sy1], fill=(220, 38, 38, 45))
            d.rectangle([0, sy2, self.width, self.height], fill=(220, 38, 38, 45))
            d.rectangle([sx2, sy1, self.width, sy2], fill=(220, 38, 38, 45))
            d.rectangle([sx1, sy1, sx2, sy2], outline=(34, 197, 94, 235), width=max(2, int(round(4 * self.scale))))
            fnt = get_font("mono_bold", max(12, int(round(20 * self.scale))))
            d.text((sx1 + 10, sy1 + 8), "SAFE ZONE (REELS + SHORTS + TIKTOK)", fill=(34, 197, 94, 240), font=fnt)
        else:
            sb = SAFEZONE_LANDSCAPE
            sx1, sy1 = int(sb["x1"] * self.width), int(sb["y1"] * self.height)
            sx2, sy2 = int(sb["x2"] * self.width), int(sb["y2"] * self.height)
            d.rectangle([sx1, sy1, sx2, sy2], outline=(34, 197, 94, 235), width=max(2, int(round(4 * self.scale))))
            fnt = get_font("mono_bold", max(12, int(round(20 * self.scale))))
            d.text((sx1 + 10, sy1 + 8), "TITLE-SAFE CANVAS BOUNDS (16:9)", fill=(34, 197, 94, 240), font=fnt)

    def render_frame(self, frame_idx: int, show_safezone: bool = False) -> Image.Image:
        t = min(self.total_duration - 1e-6, max(0.0, frame_idx / self.fps))
        active_idx = len(self.scene_timings) - 1
        for i, (s_start, s_end, _) in enumerate(self.scene_timings):
            if s_start <= t < s_end:
                active_idx = i
                break

        self._evict_old_scene_caches(active_idx)
        s_start, s_end, scene = self.scene_timings[active_idx]
        local_t = t - s_start
        canvas = self._render_scene_frame(active_idx, scene, local_t)

        trans = scene.get("transition", "cut")
        trans_dur = max(0.10, float(scene.get("transition_duration", 0.45)))
        if active_idx > 0 and trans != "cut" and local_t < trans_dur:
            prev_start, prev_end, prev_scene = self.scene_timings[active_idx - 1]
            prev_canvas = self._render_scene_frame(active_idx - 1, prev_scene, max(0.0, prev_end - prev_start - 0.01))
            p = apply_easing(local_t / trans_dur, "ease_in_out")

            if trans == "crossfade":
                canvas = Image.blend(prev_canvas, canvas, p)
            elif trans == "wipe_left":
                cut_x = int(round((1.0 - p) * self.width))
                composed = prev_canvas.copy()
                composed.paste(canvas.crop((cut_x, 0, self.width, self.height)), (cut_x, 0))
                canvas = composed
            elif trans == "wipe_up":
                cut_y = int(round((1.0 - p) * self.height))
                composed = prev_canvas.copy()
                composed.paste(canvas.crop((0, cut_y, self.width, self.height)), (0, cut_y))
                canvas = composed
            elif trans == "dip_to_black":
                black = Image.new("RGB", (self.width, self.height), (5, 6, 8))
                if p < 0.5:
                    canvas = Image.blend(prev_canvas, black, p * 2.0)
                else:
                    canvas = Image.blend(black, canvas, (p - 0.5) * 2.0)

        if show_safezone:
            self._draw_safezone_overlay(canvas)

        return canvas

    def export_cue_sheet(self) -> list[dict[str, Any]]:
        cues = []
        for idx, (s_start, _, scene) in enumerate(self.scene_timings):
            sid = scene.get("id", f"scene_{idx + 1}")
            trans = scene.get("transition", "cut")
            if idx > 0 and trans != "cut":
                cues.append({
                    "time_s": round(s_start, 3),
                    "frame": int(round(s_start * self.fps)),
                    "scene": sid,
                    "suggested_sfx": "cinematic_whoosh" if "wipe" in trans else "ambient_swell",
                    "detail": f"Transition '{trans}' into {sid}",
                })
            for layer in scene.get("layers") or []:
                lt = layer.get("type", "")
                if lt in UI_LAYERS:
                    t_abs = s_start + float(layer.get("start", 0.0))
                    cues.append({
                        "time_s": round(t_abs, 3),
                        "frame": int(round(t_abs * self.fps)),
                        "scene": sid,
                        "layer_type": lt,
                        "suggested_sfx": "deep_boom_hit" if lt in ("title_card", "stat_callout") else "subtle_text_tick",
                    })
        cues.sort(key=lambda c: c["time_s"])
        return cues
