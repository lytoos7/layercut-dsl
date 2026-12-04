#!/usr/bin/env python3
"""
svg_compiler.py (v1.0.2): Deterministic LayerCut DSL -> Vector SVG compiler.
Compiles any frame of a YAML/JSON LayerCut storyboard into a standalone
<svg viewBox="0 0 W H"> document with 2.5D depth-stratified parallax transforms,
multi-stop sky gradients, flat-cinematic silhouettes, animated actors, particles,
and documentary typography.

Can be exported directly (--export-svg) or rasterized via `resvg` (--backend resvg).
"""

import html
import math
import random
from pathlib import Path
from typing import Any

from layercut_engine import (
    DEFAULT_ANCHOR,
    UI_LAYERS,
    WORLD_LAYERS,
    apply_easing,
    blend_rgb,
    hex_to_rgb,
    load_palettes,
    measure_ui_layer_layout,
    resolve_anchor_center,
    with_haze,
)


def _rgb_hex(rgb: tuple[int, int, int]) -> str:
    return f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"


def _haze_hex(spec: str, palette: dict[str, Any], haze: float = 0.0) -> str:
    r, g, b, _ = with_haze(spec, palette, haze=haze)
    return f"#{r:02X}{g:02X}{b:02X}"


def _esc(text: Any) -> str:
    return html.escape(str(text), quote=True)


def _pts_str(pts: list[tuple[float, float]]) -> str:
    return " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)


def _parallax_transform(w: int, h: int, cam_x: float, cam_y: float, cam_zoom: float, depth: float, extra_dy: float = 0.0) -> str:
    z = max(0.75, 1.0 + (cam_zoom - 1.0) * (0.30 + 0.70 * depth))
    tx = -cam_x * depth * w
    ty = -cam_y * depth * h + extra_dy
    cx, cy = w / 2.0, h / 2.0
    return f"translate({cx + tx:.2f} {cy + ty:.2f}) scale({z:.4f}) translate({-cx:.2f} {-cy:.2f})"


class LayerCutSVGCompiler:
    """Compiles LayerCut DSL storyboards into frame-accurate standalone SVG documents."""

    def __init__(self, storyboard: dict[str, Any], proxy_scale: float = 1.0):
        self.sb = storyboard
        self.proxy_scale = max(0.2, min(1.0, float(proxy_scale)))
        self.palettes = load_palettes()
        pal_name = storyboard.get("palette", "nusantara-gold")
        if pal_name not in self.palettes:
            raise ValueError(f"Unknown palette '{pal_name}'.")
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
        self.vignette = max(0.0, min(0.85, float(storyboard.get("vignette", 0.30))))
        self.letterbox = bool(storyboard.get("letterbox", False))

        self.scenes = storyboard.get("scenes", [])
        self.scene_timings: list[tuple[float, float, dict[str, Any]]] = []
        cursor = 0.0
        for sc in self.scenes:
            dur = float(sc.get("duration", 4.0))
            self.scene_timings.append((cursor, cursor + dur, sc))
            cursor += dur
        self.total_duration = cursor
        self.total_frames = max(1, int(round(self.total_duration * self.fps)))

    def _scene_palette(self, scene: dict[str, Any]) -> dict[str, Any]:
        if scene.get("palette") and scene["palette"] in self.palettes:
            return dict(self.palettes[scene["palette"]])
        return self.palette

    def _svg_actor(self, layer: dict[str, Any], palette: dict[str, Any], local_t: float, dur: float) -> str:
        w, h, sc = self.width, self.height, self.scale
        variant = layer.get("variant", "traveler")
        motion = layer.get("motion", "walk_right")
        asc = float(layer.get("scale", 1.0)) * sc
        haze = float(layer.get("haze", 0.0))
        fill = _haze_hex(layer.get("color", "near_layer"), palette, haze=haze)
        acc = _haze_hex(layer.get("accent_color", "accent"), palette, haze=haze * 0.5)

        bx = float(layer.get("x", 0.36)) * w
        by = float(layer.get("y", 0.72)) * h
        speed = float(layer.get("speed", 0.035))
        u = local_t / max(0.1, dur)

        dx = 0.0
        bob = 0.0
        stride = 0.0
        facing = 1.0
        if motion == "walk_right":
            dx = (u - 0.5) * speed * 2.0 * w
            bob = abs(math.sin(local_t * 6.0)) * (-5.5 * asc)
            stride = math.sin(local_t * 6.0) * (16.0 * asc)
        elif motion == "walk_left":
            facing = -1.0
            dx = (0.5 - u) * speed * 2.0 * w
            bob = abs(math.sin(local_t * 6.0)) * (-5.5 * asc)
            stride = math.sin(local_t * 6.0) * (16.0 * asc)
        elif motion == "ride_right":
            dx = (u - 0.5) * speed * 3.0 * w
            bob = math.sin(local_t * 8.0) * (4.0 * asc)
        elif motion == "stand_breathe":
            bob = math.sin(local_t * 2.4) * (2.0 * asc)

        cx = bx + dx
        cy = by + bob
        els = []
        if variant == "crowd":
            offsets = [(-48, 0, 0.85), (0, -4, 1.0), (46, 2, 0.90)]
        else:
            offsets = [(0, 0, 1.0)]

        for ox_u, oy_u, s_m in offsets:
            s = asc * s_m
            px = cx + ox_u * asc
            py = cy + oy_u * asc
            # Legs
            els.append(f'<line x1="{px - 4*s:.1f}" y1="{py - 44*s:.1f}" x2="{px - 10*s - stride*0.6:.1f}" y2="{py:.1f}" stroke="{fill}" stroke-width="{9*s:.1f}" stroke-linecap="round"/>')
            els.append(f'<line x1="{px + 4*s:.1f}" y1="{py - 44*s:.1f}" x2="{px + 10*s + stride*0.6:.1f}" y2="{py:.1f}" stroke="{fill}" stroke-width="{9*s:.1f}" stroke-linecap="round"/>')
            # Torso / cloak silhouette
            cloak = [
                (px - 14*s, py - 96*s),
                (px + 14*s, py - 96*s),
                (px + (22 if variant in ("traveler", "scholar") else 16)*s, py - 38*s),
                (px - (24 if variant in ("traveler", "scholar") else 16)*s, py - 38*s),
            ]
            els.append(f'<polygon points="{_pts_str(cloak)}" fill="{fill}"/>')
            # Head
            els.append(f'<circle cx="{px:.1f}" cy="{py - 112*s:.1f}" r="{13*s:.1f}" fill="{fill}"/>')
            # Variant prop
            if variant == "traveler":
                # Walking staff & conical cap
                hat = [(px - 24*s, py - 118*s), (px, py - 134*s), (px + 24*s, py - 118*s)]
                els.append(f'<polygon points="{_pts_str(hat)}" fill="{fill}"/>')
                els.append(f'<line x1="{px + 20*facing*s:.1f}" y1="{py - 122*s:.1f}" x2="{px + 28*facing*s:.1f}" y2="{py:.1f}" stroke="{fill}" stroke-width="{4.5*s:.1f}"/>')
                # Warm lantern accent
                els.append(f'<circle cx="{px + 24*facing*s:.1f}" cy="{py - 92*s:.1f}" r="{6*s:.1f}" fill="{acc}" opacity="0.9"/>')
            elif variant == "scholar":
                # Scroll held forward
                els.append(f'<rect x="{px + 10*facing*s:.1f}" y="{py - 84*s:.1f}" width="{18*s:.1f}" height="{6*s:.1f}" rx="2" fill="{acc}"/>')
            elif variant == "sailor":
                # Spyglass / oar
                els.append(f'<line x1="{px - 16*s:.1f}" y1="{py - 72*s:.1f}" x2="{px + 34*facing*s:.1f}" y2="{py - 104*s:.1f}" stroke="{fill}" stroke-width="{5*s:.1f}"/>')
            elif variant == "rider":
                # Stylized mount silhouette beneath rider
                mount = [(px - 44*s, py - 24*s), (px + 36*s, py - 28*s), (px + 54*s, py - 58*s), (px + 38*s, py - 46*s), (px + 26*s, py), (px - 36*s, py)]
                els.append(f'<polygon points="{_pts_str(mount)}" fill="{fill}"/>')
        return "".join(els)

    def compile_frame_svg(self, frame_idx: int) -> str:
        t = min(self.total_duration - 1e-6, max(0.0, frame_idx / self.fps))
        active_idx = len(self.scene_timings) - 1
        for i, (s_start, s_end, _) in enumerate(self.scene_timings):
            if s_start <= t < s_end:
                active_idx = i
                break

        s_start, s_end, scene = self.scene_timings[active_idx]
        dur = max(0.05, s_end - s_start)
        local_t = t - s_start
        palette = self._scene_palette(scene)
        cam = scene.get("camera") or {}
        u = apply_easing(local_t / dur, cam.get("easing", "ease_in_out"))
        px_r = cam.get("pan_x", [0.0, 0.0])
        py_r = cam.get("pan_y", [0.0, 0.0])
        zm_r = cam.get("zoom", [1.0, 1.06])
        cam_x = float(px_r[0]) + (float(px_r[1]) - float(px_r[0])) * u
        cam_y = float(py_r[0]) + (float(py_r[1]) - float(py_r[0])) * u
        cam_zoom = float(zm_r[0]) + (float(zm_r[1]) - float(zm_r[0])) * u

        w, h, sc = self.width, self.height, self.scale
        defs: list[str] = []
        body: list[str] = []

        # Default sky fallback background
        body.append(f'<rect width="{w}" height="{h}" fill="{_rgb_hex(hex_to_rgb("sky_top", palette))}"/>')

        for li, layer in enumerate(scene.get("layers", [])):
            ltype = layer.get("type", "")
            lseed = self.seed + active_idx * 1009 + li * 97
            depth = float(layer.get("depth", {
                "sky_gradient": 0.0, "celestial": 0.08, "mountains": 0.28,
                "ocean": 0.50, "architecture": 0.62, "actor_layer": 0.88,
                "image_layer": 0.80, "foreground_frame": 1.22, "particles": 0.95,
            }.get(ltype, 0.50)))

            if ltype == "sky_gradient":
                gid = f"sky_{active_idx}_{li}"
                c1 = _rgb_hex(hex_to_rgb(layer.get("top", "sky_top"), palette))
                c2 = _rgb_hex(hex_to_rgb(layer.get("mid", "sky_mid"), palette))
                c3 = _rgb_hex(hex_to_rgb(layer.get("horizon", "sky_horizon"), palette))
                ms = int(round(float(layer.get("mid_stop", 0.48)) * 100))
                defs.append(
                    f'<linearGradient id="{gid}" x1="0" y1="0" x2="0" y2="1">'
                    f'<stop offset="0%" stop-color="{c1}"/>'
                    f'<stop offset="{ms}%" stop-color="{c2}"/>'
                    f'<stop offset="100%" stop-color="{c3}"/></linearGradient>'
                )
                body.append(f'<rect width="{w}" height="{h}" fill="url(#{gid})"/>')

            elif ltype == "celestial":
                tf = _parallax_transform(w, h, cam_x, cam_y, cam_zoom, depth)
                cx = float(layer.get("x", 0.50)) * w
                cy = float(layer.get("y", 0.34)) * h
                rad = float(layer.get("radius", 0.13)) * min(w, h)
                col = _rgb_hex(hex_to_rgb(layer.get("color", "sun_color"), palette))
                glow = float(layer.get("glow", 0.65))
                parts = []
                if glow > 0:
                    for mult, op in [(2.5, 0.08), (1.9, 0.14), (1.45, 0.22)]:
                        parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{rad*mult:.1f}" fill="{col}" opacity="{op*glow:.3f}"/>')
                variant = layer.get("variant", "sun")
                if variant == "eclipse":
                    parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{rad*1.07:.1f}" fill="{col}" opacity="0.92"/>')
                    parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{rad*0.96:.1f}" fill="{_rgb_hex(hex_to_rgb("sky_top", palette))}"/>')
                elif variant == "moon":
                    mid = f"moon_mask_{active_idx}_{li}"
                    defs.append(
                        f'<mask id="{mid}"><rect width="{w}" height="{h}" fill="white"/>'
                        f'<circle cx="{cx + rad*0.42:.1f}" cy="{cy - rad*0.22:.1f}" r="{rad*0.92:.1f}" fill="black"/></mask>'
                    )
                    parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{rad:.1f}" fill="{col}" mask="url(#{mid})"/>')
                else:
                    parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{rad:.1f}" fill="{col}"/>')
                body.append(f'<g transform="{tf}">{"".join(parts)}</g>')

            elif ltype == "mountains":
                tf = _parallax_transform(w, h, cam_x, cam_y, cam_zoom, depth)
                ridges = max(1, min(4, int(layer.get("ridges", 2))))
                base_y = float(layer.get("y", 0.64)) * h
                amp_h = float(layer.get("height", 0.20)) * h
                base_col = layer.get("color", "far_layer")
                base_haze = float(layer.get("haze", 0.25))
                seed = int(layer.get("seed", lseed))
                polys = []
                pad = w * 0.22
                for ri in range(ridges):
                    rng = random.Random(seed + ri * 409)
                    frac = ri / max(1, ridges - 1) if ridges > 1 else 1.0
                    ridge_y = base_y + (ri - (ridges - 1) * 0.4) * (amp_h * 0.28)
                    ridge_h = amp_h * (1.0 - frac * 0.22)
                    haze = max(0.0, base_haze * (1.0 - frac * 0.55))
                    r_c, g_c, b_c, _ = with_haze(base_col, palette, haze=haze)
                    if ri > 0:
                        r_c, g_c, b_c = int(r_c * (1 - 0.14 * frac)), int(g_c * (1 - 0.14 * frac)), int(b_c * (1 - 0.14 * frac))
                    steps = max(12, int(layer.get("peaks", 9)) * 2)
                    pts = [(-pad, h * 1.25)]
                    ph1, ph2 = rng.uniform(0, math.pi * 2), rng.uniform(0, math.pi * 2)
                    for s in range(steps + 1):
                        su = s / steps
                        x = -pad + (w + pad * 2) * su
                        wave = 0.55 * abs(math.sin(su * math.pi * (2.6 + ri * 0.7) + ph1)) + 0.30 * abs(math.sin(su * math.pi * (5.8 + ri * 1.1) + ph2)) + rng.uniform(-0.08, 0.12)
                        pts.append((x, ridge_y - ridge_h * max(0.05, wave)))
                    pts.append((w + pad, h * 1.25))
                    polys.append(f'<polygon points="{_pts_str(pts)}" fill="#{r_c:02X}{g_c:02X}{b_c:02X}"/>')
                body.append(f'<g transform="{tf}">{"".join(polys)}</g>')

            elif ltype == "ocean":
                tf = _parallax_transform(w, h, cam_x, cam_y, cam_zoom, depth)
                hy = float(layer.get("y", 0.66)) * h
                gid = f"ocean_{active_idx}_{li}"
                c_top = _haze_hex(layer.get("color", "water_color"), palette, float(layer.get("haze", 0.08)))
                c_bot = _rgb_hex(hex_to_rgb("near_layer", palette))
                defs.append(f'<linearGradient id="{gid}" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="{c_top}"/><stop offset="100%" stop-color="{c_bot}"/></linearGradient>')
                parts = [f'<rect x="{-w*0.25:.1f}" y="{hy:.1f}" width="{w*1.5:.1f}" height="{h*0.8:.1f}" fill="url(#{gid})"/>']
                if layer.get("waves", True):
                    sh_hex = _rgb_hex(hex_to_rgb(layer.get("shimmer_color", "water_shimmer"), palette))
                    rng = random.Random(lseed + 77)
                    sx = float(layer.get("shimmer_x", 0.50)) * w
                    for i in range(16):
                        frac = i / 15.0
                        wy = hy + 10 * sc + frac * (h - hy) * 0.78
                        bw = (45 + frac * 170) * sc
                        wob = math.sin(local_t * (2.2 + (i % 4) * 0.5) + i * 1.3) * (18 * sc)
                        wx = sx + wob + rng.uniform(-35, 35) * sc * frac
                        op = max(0.08, (0.55 - frac * 0.35) * (0.7 + 0.3 * math.sin(local_t * 3.0 + i)))
                        hb = max(2.0, (2.5 + frac * 4.0) * sc)
                        parts.append(f'<rect x="{wx - bw/2:.1f}" y="{wy:.1f}" width="{bw:.1f}" height="{hb:.1f}" rx="{hb/2:.1f}" fill="{sh_hex}" opacity="{op:.3f}"/>')
                body.append(f'<g transform="{tf}">{"".join(parts)}</g>')

            elif ltype == "architecture":
                bob = math.sin(local_t * 2.2 + li) * (6.0 * sc) if (layer.get("variant") == "ships" or layer.get("bob")) else 0.0
                tf = _parallax_transform(w, h, cam_x, cam_y, cam_zoom, depth, extra_dy=bob)
                variant = layer.get("variant", "temples")
                base_y = float(layer.get("y", 0.68)) * h
                asc = float(layer.get("scale", 1.0)) * sc
                haze = float(layer.get("haze", 0.10))
                col = _haze_hex(layer.get("color", "mid_layer"), palette, haze=haze)
                rim = _rgb_hex(blend_rgb(hex_to_rgb(layer.get("color", "mid_layer"), palette), hex_to_rgb("sun_color", palette), 0.22))
                acc = _haze_hex(layer.get("accent_color", "accent"), palette, haze=haze * 0.5)
                parts = []
                cx = float(layer.get("x", 0.50)) * w

                if variant == "temples":
                    # Monumental stepped temple with terrace reliefs & foreground courtyard steps
                    base_w = 640 * asc
                    cur_y = base_y
                    for tier in range(6):
                        tw = base_w * (1.0 - tier * 0.13)
                        th = (44 - tier * 3) * asc
                        parts.append(f'<rect x="{cx - tw/2:.1f}" y="{cur_y - th:.1f}" width="{tw:.1f}" height="{th + 4:.1f}" fill="{col}"/>')
                        parts.append(f'<rect x="{cx - tw/2:.1f}" y="{cur_y - th:.1f}" width="{tw:.1f}" height="{4*asc:.1f}" fill="{rim}" opacity="0.65"/>')
                        n_st = max(2, 7 - tier)
                        for k in range(n_st):
                            sx = (cx - tw * 0.43) + (tw * 0.86) * (k / max(1, n_st - 1))
                            sr = (13 - tier * 1.1) * asc
                            parts.append(f'<circle cx="{sx:.1f}" cy="{cur_y - th - sr*0.5:.1f}" r="{sr:.1f}" fill="{col}"/>')
                            parts.append(f'<polygon points="{_pts_str([(sx-sr*0.35, cur_y-th-sr*1.2),(sx, cur_y-th-sr*2.7),(sx+sr*0.35, cur_y-th-sr*1.2)])}" fill="{col}"/>')
                        cur_y -= th
                    # Grand central stupa
                    sr = 66 * asc
                    parts.append(f'<ellipse cx="{cx:.1f}" cy="{cur_y - sr*0.55:.1f}" rx="{sr:.1f}" ry="{sr*0.92:.1f}" fill="{col}"/>')
                    parts.append(f'<polygon points="{_pts_str([(cx-18*asc, cur_y-sr*1.3),(cx, cur_y-sr*3.0),(cx+18*asc, cur_y-sr*1.3)])}" fill="{col}"/>')
                    # Central stone stairway & tiered hillside below base_y (prevents flat empty bottom!)
                    stair_col = _haze_hex("near_layer", palette, haze=0.18)
                    parts.append(f'<polygon points="{_pts_str([(cx-42*asc, base_y-220*asc),(cx+42*asc, base_y-220*asc),(cx+115*asc, h*1.2),(cx-115*asc, h*1.2)])}" fill="{stair_col}" opacity="0.55"/>')
                    for step_i in range(4):
                        sy = base_y + step_i * 75 * asc
                        step_hex = _rgb_hex(blend_rgb(hex_to_rgb(layer.get("color", "mid_layer"), palette), hex_to_rgb("near_layer", palette), 0.22 * (step_i + 1)))
                        parts.append(f'<polygon points="{_pts_str([(-w*0.25, sy + (step_i%2)*18*asc),(cx, sy - 14*asc),(w*1.25, sy + 20*asc),(w*1.25, h*1.25),(-w*0.25, h*1.25)])}" fill="{step_hex}"/>')

                elif variant == "pyramids":
                    for dx_p, pw_p, ph_p in [(-270 * asc, 230 * asc, 165 * asc), (20 * asc, 390 * asc, 295 * asc), (320 * asc, 265 * asc, 200 * asc)]:
                        px = cx + dx_p
                        parts.append(f'<polygon points="{_pts_str([(px-pw_p/2, base_y),(px, base_y-ph_p),(px+pw_p/2, base_y)])}" fill="{col}"/>')
                        parts.append(f'<polygon points="{_pts_str([(px, base_y-ph_p),(px+pw_p*0.12, base_y),(px+pw_p/2, base_y)])}" fill="{rim}"/>')
                    # Layered desert dune contours below base_y
                    for di in range(3):
                        dy = base_y + di * 85 * asc
                        dc = _rgb_hex(blend_rgb(hex_to_rgb(layer.get("color", "mid_layer"), palette), hex_to_rgb("near_layer", palette), 0.28 * (di + 1)))
                        parts.append(f'<polygon points="{_pts_str([(-w*0.25, dy+15*asc),(w*0.35, dy-18*asc),(w*0.80, dy+24*asc),(w*1.25, dy-10*asc),(w*1.25, h*1.25),(-w*0.25, h*1.25)])}" fill="{dc}"/>')

                elif variant == "ships":
                    count = max(1, min(5, int(layer.get("count", 2))))
                    sail_hex = _haze_hex("text_muted", palette, haze=0.35)
                    for i in range(count):
                        sx = (0.28 + 0.44 * (i / max(1, count - 1) if count > 1 else 0.5)) * w
                        sy = base_y + (i % 2) * 18 * asc
                        ssc = asc * (1.0 - 0.18 * (i % 2))
                        hw, hh = 240 * ssc, 44 * ssc
                        parts.append(f'<polygon points="{_pts_str([(sx-hw*0.55, sy-hh),(sx+hw*0.58, sy-hh*1.15),(sx+hw*0.36, sy),(sx-hw*0.40, sy)])}" fill="{col}"/>')
                        for mx, mh, sw_s in [(-hw * 0.14, 210 * ssc, 105 * ssc), (hw * 0.16, 165 * ssc, 82 * ssc)]:
                            parts.append(f'<rect x="{sx+mx-3*ssc:.1f}" y="{sy-hh-mh:.1f}" width="{6*ssc:.1f}" height="{mh:.1f}" fill="{col}"/>')
                            parts.append(f'<polygon points="{_pts_str([(sx+mx+4*ssc, sy-hh-mh*0.94),(sx+mx+sw_s, sy-hh-mh*0.25),(sx+mx+4*ssc, sy-hh-14*ssc)])}" fill="{sail_hex}" opacity="0.88"/>')
                        parts.append(f'<circle cx="{sx-hw*0.46:.1f}" cy="{sy-hh-8*ssc:.1f}" r="{6*ssc:.1f}" fill="{acc}"/>')

                else:  # fortress / skyline / arches compact vector fallback
                    parts.append(f'<rect x="{-w*0.25:.1f}" y="{base_y - 110*asc:.1f}" width="{w*1.5:.1f}" height="{h*0.8:.1f}" fill="{col}"/>')
                    for tx in [w * 0.22, w * 0.78]:
                        parts.append(f'<rect x="{tx-55*asc:.1f}" y="{base_y-235*asc:.1f}" width="{110*asc:.1f}" height="{235*asc:.1f}" fill="{col}"/>')
                body.append(f'<g transform="{tf}">{"".join(parts)}</g>')

            elif ltype == "actor_layer":
                start_a = float(layer.get("start", 0.0))
                end_a = float(layer["end"]) if layer.get("end") is not None else dur
                if start_a <= local_t <= end_a:
                    tf = _parallax_transform(w, h, cam_x, cam_y, cam_zoom, depth)
                    body.append(f'<g transform="{tf}">{self._svg_actor(layer, palette, local_t - start_a, max(0.1, end_a - start_a))}</g>')

            elif ltype == "foreground_frame":
                tf = _parallax_transform(w, h, cam_x, cam_y, cam_zoom, depth)
                col = _rgb_hex(hex_to_rgb(layer.get("color", "near_layer"), palette))
                variant = layer.get("variant", "hills")
                parts = []
                if variant == "pillars":
                    pw_c = 115 * sc
                    parts.append(f'<rect x="{-w*0.2:.1f}" y="{-h*0.2:.1f}" width="{w*0.2+pw_c:.1f}" height="{h*1.4:.1f}" fill="{col}"/>')
                    parts.append(f'<rect x="{w-pw_c:.1f}" y="{-h*0.2:.1f}" width="{w*0.2+pw_c:.1f}" height="{h*1.4:.1f}" fill="{col}"/>')
                else:
                    parts.append(f'<polygon points="{_pts_str([(-w*0.2, h*1.2),(-w*0.2, h*0.74),(w*0.28, h*0.82),(w*0.56, h*1.2)])}" fill="{col}"/>')
                    parts.append(f'<polygon points="{_pts_str([(w*1.2, h*1.2),(w*1.2, h*0.71),(w*0.72, h*0.80),(w*0.44, h*1.2)])}" fill="{col}"/>')
                body.append(f'<g transform="{tf}">{"".join(parts)}</g>')

            elif ltype == "particles":
                variant = layer.get("variant", "dust")
                count = max(5, min(140, int(layer.get("count", 36))))
                speed = float(layer.get("speed", 1.0))
                col_spec = layer.get("color", "sun_color" if variant in ("dust", "stars") else ("accent_alt" if variant == "embers" else "text_primary"))
                p_hex = _rgb_hex(hex_to_rgb(col_spec, palette))
                rng = random.Random(lseed + 881)
                parts = []
                for i in range(count):
                    bx, by = rng.uniform(0.0, 1.0), rng.uniform(0.0, 1.0)
                    sz = rng.uniform(2.0, 6.0) * sc
                    ph = rng.uniform(0.0, math.pi * 2)
                    if variant == "stars" and by > 0.58:
                        continue
                    px = ((bx + local_t * 0.018 * speed - cam_x * depth * 0.4) % 1.0) * w
                    py = ((by - local_t * 0.015 * speed - cam_y * depth * 0.4) % 1.0) * h
                    op = 0.45 + 0.35 * math.sin(local_t * 2.0 + ph)
                    parts.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="{sz:.1f}" fill="{p_hex}" opacity="{op:.2f}"/>')
                body.append(f'<g>{"".join(parts)}</g>')

        # Vignette radial gradient
        if self.vignette > 0.0:
            defs.append(
                f'<radialGradient id="vig" cx="50%" cy="50%" r="72%">'
                f'<stop offset="55%" stop-color="#06080C" stop-opacity="0"/>'
                f'<stop offset="100%" stop-color="#06080C" stop-opacity="{self.vignette*0.72:.2f}"/></radialGradient>'
            )
            body.append(f'<rect width="{w}" height="{h}" fill="url(#vig)"/>')

        # Screen-space UI layers
        for li, layer in enumerate(scene.get("layers", [])):
            ltype = layer.get("type", "")
            if ltype not in UI_LAYERS:
                continue
            start = float(layer.get("start", 0.0))
            end = float(layer["end"]) if layer.get("end") is not None else dur
            if local_t < start or local_t > end:
                continue
            lay = measure_ui_layer_layout(layer, w, h)
            pbg = _rgb_hex(hex_to_rgb(layer.get("panel_bg", "panel_bg"), palette))
            acc = _rgb_hex(hex_to_rgb(layer.get("accent_color", "accent"), palette))
            txt_p = _rgb_hex(hex_to_rgb(layer.get("text_color", "text_primary"), palette))
            txt_m = _rgb_hex(hex_to_rgb("text_muted", palette))
            cx, cy, bw, bh = lay["cx"], lay["cy"], lay["box_w"], lay["box_h"]
            x0, y0 = cx - bw / 2.0, cy - bh / 2.0

            if ltype == "title_card":
                if layer.get("backdrop", True):
                    body.append(f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="{14*sc:.1f}" fill="{pbg}" opacity="0.62"/>')
                cur_y = y0 + 28 * sc
                if layer.get("kicker"):
                    ks = max(12, int(round(lay["eff_font_px"] * 0.36)))
                    body.append(f'<text x="{cx:.1f}" y="{cur_y + ks:.1f}" text-anchor="middle" font-family="monospace" font-weight="700" font-size="{ks}" fill="{acc}">{_esc(str(layer["kicker"]).upper())}</text>')
                    cur_y += ks + 18 * sc
                for ln in lay["t_lines"]:
                    body.append(f'<text x="{cx:.1f}" y="{cur_y + lay["eff_font_px"]*0.88:.1f}" text-anchor="middle" font-family="serif" font-weight="700" font-size="{lay["eff_font_px"]}" fill="{txt_p}">{_esc(ln)}</text>')
                    cur_y += lay["t_lh"]
                rw = min(bw * 0.42, 180 * sc)
                body.append(f'<rect x="{cx-rw/2:.1f}" y="{cur_y+6*sc:.1f}" width="{rw:.1f}" height="{4*sc:.1f}" fill="{acc}"/>')
                cur_y += 22 * sc
                ss = max(12, int(round(lay["eff_font_px"] * 0.48)))
                for ln in lay["s_lines"]:
                    body.append(f'<text x="{cx:.1f}" y="{cur_y + ss:.1f}" text-anchor="middle" font-family="sans-serif" font-weight="700" font-size="{ss}" fill="{txt_m}">{_esc(ln)}</text>')
                    cur_y += lay["s_lh"]
            elif ltype == "caption_bar":
                body.append(f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="{14*sc:.1f}" fill="{pbg}" opacity="0.78"/>')
                body.append(f'<rect x="{x0+bw*0.35:.1f}" y="{y0:.1f}" width="{bw*0.30:.1f}" height="{4*sc:.1f}" fill="{acc}"/>')
                total_th = len(lay["lines"]) * lay["lh"]
                cur_y = cy - total_th / 2.0
                for ln in lay["lines"]:
                    body.append(f'<text x="{cx:.1f}" y="{cur_y + lay["eff_font_px"]*0.9:.1f}" text-anchor="middle" font-family="sans-serif" font-weight="700" font-size="{lay["eff_font_px"]}" fill="{txt_p}">{_esc(ln)}</text>')
                    cur_y += lay["lh"]
            elif ltype == "lower_third":
                bar_w = max(6.0, 10.0 * sc)
                body.append(f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="{10*sc:.1f}" fill="{pbg}" opacity="0.82"/>')
                body.append(f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" fill="{acc}"/>')
                tx = x0 + bar_w + 20 * sc
                body.append(f'<text x="{tx:.1f}" y="{y0 + bh*0.44:.1f}" font-family="sans-serif" font-weight="700" font-size="{lay["eff_font_px"]}" fill="{txt_p}">{_esc(layer.get("title", ""))}</text>')
                if layer.get("subtitle"):
                    ss = max(12, int(round(lay["eff_font_px"] * 0.68)))
                    body.append(f'<text x="{tx:.1f}" y="{y0 + bh*0.78:.1f}" font-family="monospace" font-weight="700" font-size="{ss}" fill="{acc}">{_esc(str(layer["subtitle"]).upper())}</text>')
            elif ltype == "stat_callout":
                body.append(f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="{16*sc:.1f}" fill="{pbg}" opacity="0.74" stroke="{acc}" stroke-width="{3*sc:.1f}"/>')
                body.append(f'<text x="{cx:.1f}" y="{y0 + lay["pad_y"] + lay["eff_font_px"]*0.85:.1f}" text-anchor="middle" font-family="sans-serif" font-weight="700" font-size="{lay["eff_font_px"]}" fill="{acc}">{_esc(layer.get("value", ""))}</text>')
                if layer.get("label"):
                    ls = max(14, int(round(lay["eff_font_px"] * 0.30)))
                    body.append(f'<text x="{cx:.1f}" y="{y0 + bh - lay["pad_y"]*0.75:.1f}" text-anchor="middle" font-family="monospace" font-weight="700" font-size="{ls}" fill="{txt_p}">{_esc(str(layer["label"]).upper())}</text>')

        if self.letterbox:
            bh_lb = max(8, int(round(h * 0.075)))
            body.append(f'<rect x="0" y="0" width="{w}" height="{bh_lb}" fill="#040508"/>')
            body.append(f'<rect x="0" y="{h - bh_lb}" width="{w}" height="{bh_lb}" fill="#040508"/>')

        defs_block = f"<defs>{''.join(defs)}</defs>" if defs else ""
        return (
            f'<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">\n'
            f'{defs_block}\n'
            f'{"".join(body)}\n'
            f'</svg>\n'
        )
