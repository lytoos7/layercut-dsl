#!/usr/bin/env python3
"""
validate_dsl.py (v1.1.3): Strict, transparent pre-render validator for
LayerCut DSL (.yaml, .yml, .json) storyboards.

Checks:
- Schema integrity & normalized coordinate/dimension bounds (rejects pixel coords as ERROR)
- Camera ranges, depth range (0.0..2.0), easing, transition, anchor, enter/exit, variants, & actor motions
- Transparent reporting: if coordinate validation fails on a layer, all non-geometric checks
  still run and any skipped geometric checks (bounding-box, readability, safe-zone, overlap)
  are explicitly reported in both warnings and JSON `skipped_checks`.
- Pairwise overlap detection among simultaneously active UI/typography layers
- Font readability floor & caption overflow checks
- Aspect-ratio-aware safe-zone checks (9:16 mobile HUD vs landscape/square 5% canvas bounds)
"""

import argparse
import json
import sys
from pathlib import Path

# Bootstrap: sibling modules must be importable even when this file is
# imported (not run as a script) or re-imported by a multiprocessing
# `spawn` worker, where the caller's runtime sys.path mutations are absent.
_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from dsl_parser import load_dsl_file
from layercut_engine import (
    SAFEZONE_9_16,
    SAFEZONE_LANDSCAPE,
    SUPPORTED_ACTOR_MOTIONS,
    SUPPORTED_ANCHORS,
    SUPPORTED_EASINGS,
    SUPPORTED_LAYERS,
    SUPPORTED_TRANSITIONS,
    SUPPORTED_UI_ENTERS,
    SUPPORTED_UI_EXITS,
    SUPPORTED_VARIANTS,
    UI_LAYERS,
    load_palettes,
    measure_ui_layer_layout,
)


def compute_overlap_fraction(
    box_a: tuple[float, float, float, float],
    box_b: tuple[float, float, float, float],
) -> tuple[float, float]:
    ix1 = max(box_a[0], box_b[0])
    iy1 = max(box_a[1], box_b[1])
    ix2 = min(box_a[2], box_b[2])
    iy2 = min(box_a[3], box_b[3])
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0, 0.0
    inter = (ix2 - ix1) * (iy2 - iy1)
    area_a = max(1e-9, (box_a[2] - box_a[0]) * (box_a[3] - box_a[1]))
    area_b = max(1e-9, (box_b[2] - box_b[0]) * (box_b[3] - box_b[1]))
    return inter, inter / min(area_a, area_b)


def _validate_normalized_coords(layer: dict, sid: str, li: int, errors: list[dict]) -> bool:
    ok = True
    for pos_field in ("x", "y"):
        if pos_field in layer:
            # _is_number rejects bool, explicit null, and numeric strings
            # alike: the engines call float() on these fields, and a value
            # like "0.5" or None must fail here, not slip through float().
            if not _is_number(layer[pos_field]):
                errors.append({"rule": "invalid-coordinate-type", "scene": sid, "layer": li,
                               "detail": f"`{pos_field}` must be a normalized float (0.0-1.0), got {layer[pos_field]!r}."})
                ok = False
                continue
            val = float(layer[pos_field])
            if val < -0.25 or val > 1.25:
                hint = " (looks like pixel coordinates; use normalized 0.0-1.0 ratios)" if abs(val) > 2.0 else ""
                errors.append({
                    "rule": "coordinate-out-of-range",
                    "scene": sid,
                    "layer": li,
                    "detail": f"`{pos_field}={val:g}` is outside normalized ratio bounds [-0.25, 1.25]{hint}.",
                })
                ok = False

    for dim_field, max_v in [("w", 1.5), ("h", 1.5), ("height", 1.2), ("radius", 0.6), ("font_size", 0.35), ("max_width", 1.0)]:
        if dim_field in layer:
            if not _is_number(layer[dim_field]):
                errors.append({"rule": "invalid-dimension-type", "scene": sid, "layer": li,
                               "detail": f"`{dim_field}` must be a positive normalized ratio, got {layer[dim_field]!r}."})
                ok = False
                continue
            val = float(layer[dim_field])
            if val <= 0.0 or val > max_v:
                hint = " (looks like pixel units; use normalized 0.0-1.0 ratios)" if val > 2.0 else ""
                errors.append({
                    "rule": "dimension-out-of-range",
                    "scene": sid,
                    "layer": li,
                    "detail": f"`{dim_field}={val:g}` is outside valid ratio range (0.0, {max_v}]{hint}.",
                })
                ok = False

    if "depth" in layer:
        if not _is_number(layer["depth"]):
            errors.append({"rule": "invalid-depth-type", "scene": sid, "layer": li,
                           "detail": f"`depth` must be numeric, got {layer['depth']!r}."})
            ok = False
        else:
            dval = float(layer["depth"])
            if dval < 0.0 or dval > 2.0:
                errors.append({"rule": "depth-out-of-range", "scene": sid, "layer": li,
                               "detail": f"`depth={dval:g}` must be in [0.0, 2.0]."})
                ok = False

    return ok


def _is_number(value) -> bool:
    """True for real numeric values; bool is rejected even though it is an
    int subclass, because `float(True)` would otherwise smuggle it through."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


# Layer fields the engines convert with float()/int() at render time.
# Validated for every layer type: a mistyped value is meaningless anywhere,
# and on the layers that consume the field it would crash the renderer.
RENDER_NUMERIC_FIELDS = (
    "seed", "vignette", "scale", "haze", "glow", "ridges", "peaks",
    "count", "speed", "sprite_fps", "mid_stop", "shimmer_x",
)


def _safe_float(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _safe_int(value, default: int) -> int:
    # bool must fall back to the default: int(float(False)) == 0 would
    # otherwise turn `width: false` into a zero-width canvas downstream.
    if isinstance(value, bool):
        return default
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def validate_dsl(storyboard: dict, storyboard_dir: Path | None = None) -> dict:
    errors: list[dict] = []
    warnings: list[dict] = []
    skipped_checks: list[dict] = []
    base_dir = storyboard_dir or Path(".")
    palettes = load_palettes()

    if not isinstance(storyboard, dict):
        return {
            "valid": False, "version": "1.1.3", "safezone_profile": "landscape-5pct-bounds",
            "errors": [{"rule": "invalid-storyboard", "detail": "Storyboard root must be a mapping/object."}],
            "warnings": [], "skipped_checks": [], "total_duration_s": 0.0, "total_frames": 0,
        }

    for field in ("width", "height", "fps"):
        if field in storyboard and not _is_number(storyboard[field]):
            errors.append({"rule": "invalid-root-field-type",
                           "detail": f"`{field}` must be a number, got {storyboard[field]!r}; a safe default was used for the remaining checks."})
    # Root render fields: both engines call int()/float() on these at
    # construction time, so a non-numeric value must fail here, not crash
    # the renderer. _is_number also rejects bool (True is not a seed) and
    # an explicit YAML null (`seed:` with no value) is an error too: the
    # engines' .get(key, default) returns None for a present-but-null key.
    for field in ("seed", "vignette"):
        if field in storyboard and not _is_number(storyboard[field]):
            errors.append({"rule": "invalid-root-field-type",
                           "detail": f"`{field}` must be a number, got {storyboard[field]!r}; a safe default was used for the remaining checks."})
    w = _safe_int(storyboard.get("width", 1080), 1080)
    h = _safe_int(storyboard.get("height", 1920), 1920)
    fps = _safe_int(storyboard.get("fps", 24), 24)

    if w < 128 or h < 128:
        errors.append({"rule": "invalid-dimensions", "detail": f"Canvas {w}x{h} is too small (minimum 128x128); safe defaults were used for the remaining checks."})
        # Reset to safe defaults so the geometric checks below can never
        # divide by a ~zero canvas (measure_ui_layer_layout divides by
        # width/height): the validator must always return a report.
        if w < 128:
            w = 1080
        if h < 128:
            h = 1920
    if fps < 1 or fps > 60:
        errors.append({"rule": "invalid-fps", "detail": f"FPS {fps} out of range (1-60); a safe default was used for the remaining checks."})
        fps = 24
    pal = storyboard.get("palette", "nusantara-gold")
    is_vertical = h > w
    safezone_profile = "vertical-9x16-hud" if is_vertical else "landscape-5pct-bounds"
    min_readable_px = max(20, int(round(0.017 * h)))
    if pal not in palettes:
        errors.append({"rule": "unknown-palette", "detail": f"Palette '{pal}' not found. Valid: {sorted(palettes.keys())}."})

    scenes = storyboard.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        errors.append({"rule": "missing-scenes", "detail": "Storyboard must contain a non-empty 'scenes' list."})
        return {
            "valid": False,
            "version": "1.1.3",
            "safezone_profile": safezone_profile,
            "errors": errors,
            "warnings": warnings,
            "skipped_checks": skipped_checks,
            "total_duration_s": 0.0,
            "total_frames": 0,
        }

    total_duration = 0.0
    for si, sc in enumerate(scenes):
        if not isinstance(sc, dict):
            errors.append({"rule": "invalid-scene-type", "scene": f"scene_{si + 1}",
                           "detail": f"Scene #{si} must be a mapping/object, got {type(sc).__name__}."})
            continue
        sid = sc.get("id", f"scene_{si + 1}")
        if "duration" in sc and not _is_number(sc["duration"]):
            errors.append({"rule": "invalid-duration-type", "scene": sid,
                           "detail": f"Scene duration must be a number, got {sc['duration']!r}."})
        dur = _safe_float(sc.get("duration", 0.0), 0.0)
        if dur <= 0:
            errors.append({"rule": "invalid-duration", "scene": sid, "detail": f"Scene duration ({dur}) must be > 0."})
            continue
        total_duration += dur

        if sc.get("palette") and sc["palette"] not in palettes:
            errors.append({"rule": "unknown-palette", "scene": sid, "detail": f"Scene palette '{sc['palette']}' not found."})

        trans = sc.get("transition", "cut")
        if trans not in SUPPORTED_TRANSITIONS:
            errors.append({"rule": "unknown-transition", "scene": sid, "detail": f"Unsupported transition '{trans}'. Valid: {sorted(SUPPORTED_TRANSITIONS)}."})

        # The engine calls float() on transition_duration at render time, so
        # a non-numeric or non-positive value must fail here, not mid-render.
        if "transition_duration" in sc:
            td = sc["transition_duration"]
            if not _is_number(td):
                errors.append({"rule": "invalid-transition-duration-type", "scene": sid,
                               "detail": f"`transition_duration` must be a number of seconds, got {td!r}."})
            elif float(td) <= 0:
                errors.append({"rule": "invalid-transition-duration", "scene": sid,
                               "detail": f"`transition_duration` must be > 0 seconds, got {td!r}."})

        cam = sc.get("camera") or {}
        if not isinstance(cam, dict):
            errors.append({"rule": "invalid-camera-type", "scene": sid,
                           "detail": f"`camera` must be a mapping/object, got {type(cam).__name__}."})
            cam = {}
        if cam:
            easing = cam.get("easing", "ease_in_out")
            if easing not in SUPPORTED_EASINGS:
                errors.append({"rule": "unknown-easing", "scene": sid, "detail": f"Unsupported camera easing '{easing}'."})
            for k in ("pan_x", "pan_y"):
                if k in cam:
                    rng = cam[k]
                    if not isinstance(rng, list) or len(rng) != 2:
                        errors.append({"rule": "invalid-camera-range", "scene": sid, "detail": f"`camera.{k}` must be a 2-element list [start, end]."})
                    elif any(not _is_number(v) for v in rng):
                        errors.append({"rule": "invalid-camera-range", "scene": sid, "detail": f"`camera.{k}` values must be numbers, got {rng!r}."})
                    elif any(abs(float(v)) > 0.15 for v in rng):
                        warnings.append({"rule": "extreme-camera-pan", "scene": sid, "detail": f"`camera.{k}={rng}` exceeds recommended ±0.15 pan range."})
            if "zoom" in cam:
                z = cam["zoom"]
                if not isinstance(z, list) or len(z) != 2:
                    errors.append({"rule": "invalid-camera-range", "scene": sid, "detail": "`camera.zoom` must be a 2-element list [start, end]."})
                elif any(not _is_number(v) for v in z):
                    errors.append({"rule": "invalid-camera-range", "scene": sid, "detail": f"`camera.zoom` values must be numbers, got {z!r}."})
                elif any(float(v) < 0.85 or float(v) > 1.45 for v in z):
                    warnings.append({"rule": "extreme-camera-zoom", "scene": sid, "detail": f"`camera.zoom={z}` outside comfortable [0.85, 1.45] range."})

        if "layers" in sc and not isinstance(sc["layers"], list):
            # Round-5 audit: an explicit null (or any non-list) `layers`
            # used to fall through to the empty-scene warning below and
            # still report valid, then crash both renderers with a
            # TypeError when they iterated it.
            errors.append({"rule": "invalid-layers-type", "scene": sid,
                           "detail": f"`layers` must be a list of layer mappings, got {type(sc['layers']).__name__}."})
            continue
        layers = sc.get("layers", [])
        if not layers:
            warnings.append({"rule": "empty-scene", "scene": sid, "detail": "Scene has no layers."})
            continue

        ui_boxes: list[tuple[int, str, tuple[float, float, float, float], float, float, bool]] = []

        for li, layer in enumerate(layers):
            if not isinstance(layer, dict):
                errors.append({"rule": "invalid-layer-type", "scene": sid, "layer": li,
                               "detail": f"Layer #{li} must be a mapping/object, got {type(layer).__name__}."})
                continue
            ltype = layer.get("type", "")
            if ltype not in SUPPORTED_LAYERS:
                errors.append({"rule": "unknown-layer-type", "scene": sid, "layer": li, "detail": f"Unsupported layer type '{ltype}'."})
                continue

            if ltype in SUPPORTED_VARIANTS and "variant" in layer:
                if layer["variant"] not in SUPPORTED_VARIANTS[ltype]:
                    errors.append({
                        "rule": "unknown-variant",
                        "scene": sid,
                        "layer": li,
                        "detail": f"Unsupported `{ltype}` variant '{layer['variant']}'. Valid: {sorted(SUPPORTED_VARIANTS[ltype])}.",
                    })

            if ltype == "actor_layer":
                motion = layer.get("motion", "walk_right")
                if motion not in SUPPORTED_ACTOR_MOTIONS:
                    errors.append({
                        "rule": "unknown-actor-motion",
                        "scene": sid,
                        "layer": li,
                        "detail": f"Unsupported `actor_layer` motion '{motion}'. Valid: {sorted(SUPPORTED_ACTOR_MOTIONS)}.",
                    })
                for sp_path in ([layer["src"]] if layer.get("src") else []) + (layer.get("sprites") if isinstance(layer.get("sprites"), list) else []):
                    p = Path(str(sp_path))
                    if not p.is_absolute():
                        p = base_dir / p
                    if not p.exists():
                        warnings.append({"rule": "missing-actor-sprite", "scene": sid, "layer": li,
                                         "detail": f"Actor sprite '{sp_path}' not found; engine will fall back to procedural silhouette."})

            if "anchor" in layer and layer["anchor"] not in SUPPORTED_ANCHORS:
                errors.append({"rule": "unknown-anchor", "scene": sid, "layer": li,
                               "detail": f"Unsupported anchor '{layer['anchor']}'. Valid: {sorted(SUPPORTED_ANCHORS)}."})

            # Render-time numeric fields: both engines call float()/int()
            # on these while drawing, so a non-numeric value (or a bool,
            # which _is_number rejects, or an explicit null) must fail
            # validation here instead of crashing the renderer mid-frame.
            for rfield in RENDER_NUMERIC_FIELDS:
                if rfield in layer and not _is_number(layer[rfield]):
                    errors.append({"rule": "invalid-render-field-type", "scene": sid, "layer": li,
                                   "detail": f"`{rfield}` must be a number, got {layer[rfield]!r}."})
                elif rfield == "scale" and rfield in layer and float(layer[rfield]) <= 0:
                    # A non-positive scale makes the skyline plate loops
                    # step by <= 0 and never terminate.
                    errors.append({"rule": "invalid-render-field-range", "scene": sid, "layer": li,
                                   "detail": f"`scale` must be > 0, got {layer[rfield]!r}."})

            # Always check external image src (non-geometric)
            if ltype == "image_layer":
                src = layer.get("src", "")
                if not src:
                    errors.append({"rule": "missing-image-src", "scene": sid, "layer": li, "detail": "`image_layer` requires `src` path."})
                else:
                    p = Path(src)
                    if not p.is_absolute():
                        p = base_dir / src
                    if not p.exists():
                        warnings.append({"rule": "missing-image-asset", "scene": sid, "layer": li,
                                         "detail": f"Image asset '{src}' not found."})

            # Timed world layers (actor / image) get the same window checks as UI layers
            if ltype in ("actor_layer", "image_layer"):
                for tfield in ("start", "end", "enter_duration", "exit_duration"):
                    if tfield in layer and not _is_number(layer[tfield]):
                        errors.append({"rule": "invalid-layer-timing-type", "scene": sid, "layer": li,
                                       "detail": f"`{tfield}` must be a number of seconds, got {layer[tfield]!r}."})
                for tfield in ("enter_duration", "exit_duration"):
                    if tfield in layer and _is_number(layer[tfield]) and float(layer[tfield]) < 0:
                        errors.append({"rule": "invalid-layer-timing-range", "scene": sid, "layer": li,
                                       "detail": f"`{tfield}` must be >= 0 seconds, got {layer[tfield]!r}."})
                if ltype == "image_layer":
                    # image_layer honours enter/exit in both engines; a typo
                    # must fail validation instead of silently not animating.
                    img_enter = layer.get("enter", "none")
                    if img_enter not in SUPPORTED_UI_ENTERS:
                        errors.append({"rule": "unknown-enter-animation", "scene": sid, "layer": li,
                                       "detail": f"Unsupported enter animation '{img_enter}'. Valid: {sorted(SUPPORTED_UI_ENTERS)}."})
                    img_exit = layer.get("exit", "none")
                    if img_exit not in SUPPORTED_UI_EXITS:
                        errors.append({"rule": "unknown-exit-animation", "scene": sid, "layer": li,
                                       "detail": f"Unsupported exit animation '{img_exit}'. Valid: {sorted(SUPPORTED_UI_EXITS)}."})
                a_start = _safe_float(layer.get("start", 0.0), 0.0)
                a_end = _safe_float(layer["end"], dur) if layer.get("end") is not None else dur
                if a_start < 0 or a_start >= dur:
                    errors.append({"rule": "start-out-of-bounds", "scene": sid, "layer": li,
                                   "detail": f"Layer start ({a_start}s) outside scene duration ({dur}s)."})
                if a_end <= a_start:
                    errors.append({"rule": "invalid-layer-window", "scene": sid, "layer": li,
                                   "detail": f"Layer end ({a_end}s) must be > start ({a_start}s)."})

            # Always run non-geometric UI timing & animation checks even if coordinates fail
            if ltype in UI_LAYERS:
                enter = layer.get("enter", "slide_up")
                if enter not in SUPPORTED_UI_ENTERS:
                    errors.append({"rule": "unknown-enter-animation", "scene": sid, "layer": li,
                                   "detail": f"Unsupported enter animation '{enter}'. Valid: {sorted(SUPPORTED_UI_ENTERS)}."})
                exit_m = layer.get("exit", "none")
                if exit_m not in SUPPORTED_UI_EXITS:
                    errors.append({"rule": "unknown-exit-animation", "scene": sid, "layer": li,
                                   "detail": f"Unsupported exit animation '{exit_m}'. Valid: {sorted(SUPPORTED_UI_EXITS)}."})

                for tfield in ("start", "end", "enter_duration", "exit_duration"):
                    if tfield in layer and not _is_number(layer[tfield]):
                        errors.append({"rule": "invalid-layer-timing-type", "scene": sid, "layer": li,
                                       "detail": f"`{tfield}` must be a number of seconds, got {layer[tfield]!r}."})
                for tfield in ("enter_duration", "exit_duration"):
                    if tfield in layer and _is_number(layer[tfield]) and float(layer[tfield]) < 0:
                        errors.append({"rule": "invalid-layer-timing-range", "scene": sid, "layer": li,
                                       "detail": f"`{tfield}` must be >= 0 seconds, got {layer[tfield]!r}."})
                start = _safe_float(layer.get("start", 0.0), 0.0)
                end = _safe_float(layer["end"], dur) if layer.get("end") is not None else dur
                if start < 0 or start >= dur:
                    errors.append({"rule": "start-out-of-bounds", "scene": sid, "layer": li,
                                   "detail": f"Layer start ({start}s) outside scene duration ({dur}s)."})
                if end <= start:
                    errors.append({"rule": "invalid-layer-window", "scene": sid, "layer": li,
                                   "detail": f"Layer end ({end}s) must be > start ({start}s)."})

            # Coordinate validation: invalid layers report skipped geometric checks explicitly.
            coords_ok = _validate_normalized_coords(layer, sid, li, errors)
            if not coords_ok:
                if ltype in UI_LAYERS:
                    skipped_list = ["bounding-box", "font-readability", "text-overflow", "safe-zone", "ui-overlap"]
                    skipped_checks.append({
                        "scene": sid,
                        "layer": li,
                        "layer_type": ltype,
                        "skipped": skipped_list,
                        "reason": "Invalid coordinate/dimension values prevented geometric layout measurement.",
                    })
                    warnings.append({
                        "rule": "checks-skipped-due-to-coord-error",
                        "scene": sid,
                        "layer": li,
                        "detail": (
                            f"Geometric checks ({', '.join(skipped_list)}) were NOT evaluated for `{ltype}` (#{li}) "
                            "because its coordinates/dimensions failed schema validation. Fix coordinates and re-run."
                        ),
                    })
                continue

            if ltype in UI_LAYERS:
                start = _safe_float(layer.get("start", 0.0), 0.0)
                end = _safe_float(layer["end"], dur) if layer.get("end") is not None else dur
                lay = measure_ui_layer_layout(layer, w, h)
                box = (lay["x1"], lay["y1"], lay["x2"], lay["y2"])
                ui_boxes.append((li, ltype, box, start, end, bool(layer.get("allow_overlap", False))))

                if lay.get("overflows"):
                    warnings.append({
                        "rule": "ui-text-overflow",
                        "scene": sid,
                        "layer": li,
                        "detail": f"`{ltype}` text overflows its box even after auto-fit ({lay['eff_font_px']}px). Increase `h`/`max_width` or shorten copy.",
                    })
                if lay["eff_font_px"] < min_readable_px:
                    warnings.append({
                        "rule": "unreadable-font-size",
                        "scene": sid,
                        "layer": li,
                        "detail": f"`{ltype}` effective font size is {lay['eff_font_px']}px (< {min_readable_px}px readability floor on {w}x{h}).",
                    })

                x1, y1, x2, y2 = box
                if is_vertical:
                    if y2 > SAFEZONE_9_16["y2"] + 0.015:
                        warnings.append({"rule": "safezone-bottom-overlap", "scene": sid, "layer": li,
                                         "detail": f"`{ltype}` bottom edge reaches y={y2:.2f} (> {SAFEZONE_9_16['y2']:.2f} Reels/Shorts/TikTok HUD limit)."})
                    if y1 < SAFEZONE_9_16["y1"] - 0.015:
                        warnings.append({"rule": "safezone-top-overlap", "scene": sid, "layer": li,
                                         "detail": f"`{ltype}` top edge starts at y={y1:.2f} (< {SAFEZONE_9_16['y1']:.2f} top HUD limit)."})
                    if x2 > SAFEZONE_9_16["x2"] + 0.02 and y2 > 0.42:
                        warnings.append({"rule": "safezone-right-overlap", "scene": sid, "layer": li,
                                         "detail": f"`{ltype}` right edge extends to x={x2:.2f} (> {SAFEZONE_9_16['x2']:.2f} right action rail)."})
                    if x1 < SAFEZONE_9_16["x1"] - 0.02 and y2 > 0.42:
                        warnings.append({"rule": "safezone-left-overlap", "scene": sid, "layer": li,
                                         "detail": f"`{ltype}` left edge starts at x={x1:.2f} (< {SAFEZONE_9_16['x1']:.2f} left HUD limit)."})
                    # Canvas-edge overflow is checked at every height: a box
                    # hanging off the canvas is wrong even in the top region
                    # that the HUD rail checks above deliberately tolerate.
                    if x1 < -0.001:
                        warnings.append({"rule": "canvas-left-overflow", "scene": sid, "layer": li,
                                         "detail": f"`{ltype}` left edge starts off-canvas at x={x1:.2f} (< 0.00)."})
                    if x2 > 1.001:
                        warnings.append({"rule": "canvas-right-overflow", "scene": sid, "layer": li,
                                         "detail": f"`{ltype}` right edge extends off-canvas to x={x2:.2f} (> 1.00)."})
                else:
                    lb = SAFEZONE_LANDSCAPE
                    if x1 < lb["x1"] or x2 > lb["x2"] or y1 < lb["y1"] or y2 > lb["y2"]:
                        warnings.append({"rule": "canvas-bounds-overflow", "scene": sid, "layer": li,
                                         "detail": f"`{ltype}` box ({x1:.2f}, {y1:.2f})-({x2:.2f}, {y2:.2f}) crosses {w}x{h} title-safe bounds [{lb['x1']:.2f}..{lb['x2']:.2f}]."})

        for i in range(len(ui_boxes)):
            idx_a, type_a, box_a, st_a, en_a, allow_a = ui_boxes[i]
            for j in range(i + 1, len(ui_boxes)):
                idx_b, type_b, box_b, st_b, en_b, allow_b = ui_boxes[j]
                if allow_a or allow_b:
                    continue
                if not (st_a < en_b and st_b < en_a):
                    continue
                _, frac = compute_overlap_fraction(box_a, box_b)
                if frac >= 0.03:
                    warnings.append({
                        "rule": "ui-layer-overlap",
                        "scene": sid,
                        "layers": [idx_a, idx_b],
                        "detail": (
                            f"`{type_b}` (#{idx_b}) overlaps `{type_a}` (#{idx_a}) by {frac * 100:.0f}% "
                            f"during {max(st_a, st_b):.2f}s–{min(en_a, en_b):.2f}s."
                        ),
                    })

    return {
        "valid": len(errors) == 0,
        "version": "1.1.3",
        "dimensions": f"{w}x{h}",
        "fps": fps,
        "palette": pal,
        "safezone_profile": safezone_profile,
        "scenes": len(scenes),
        "total_duration_s": round(total_duration, 2),
        "total_frames": int(round(total_duration * fps)),
        "errors": errors,
        "warnings": warnings,
        "skipped_checks": skipped_checks,
    }


def main():
    parser = argparse.ArgumentParser(description="Validate a LayerCut DSL (.yaml/.yml/.json) storyboard before rendering.")
    parser.add_argument("storyboard", help="Path to storyboard.yaml or storyboard.json")
    parser.add_argument("--strict", action="store_true", help="Exit with code 1 if warnings exist too")
    parser.add_argument("--json", action="store_true", help="Output JSON report")
    args = parser.parse_args()

    sb_path = Path(args.storyboard)
    if not sb_path.exists():
        print(f"Error: File not found: {sb_path}", file=sys.stderr)
        sys.exit(2)

    sb = load_dsl_file(sb_path)
    report = validate_dsl(sb, storyboard_dir=sb_path.parent)

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        status = "VALID" if report["valid"] else "INVALID"
        sz_label = "9:16 mobile safe-zone" if report["safezone_profile"] == "vertical-9x16-hud" else "landscape/square canvas bounds"
        print(f"# LayerCut DSL Validation: {status}")
        print(f"Canvas: {report['dimensions']} @ {report['fps']}fps | Palette: {report['palette']} | "
              f"Scenes: {report['scenes']} | Duration: {report['total_duration_s']}s ({report['total_frames']} frames)")
        if report["errors"]:
            print("\n## Errors")
            for e in report["errors"]:
                print(f"- [ERROR] `{e['rule']}` ({e.get('scene', 'root')}): {e['detail']}")
        if report["warnings"]:
            print("\n## Warnings")
            for w in report["warnings"]:
                print(f"- [WARN] `{w['rule']}` ({w.get('scene', 'root')}): {w['detail']}")
        if not report["errors"] and not report["warnings"]:
            print(f"All checks passed cleanly (schema, coordinates, camera, UI overlaps, readability, and {sz_label}).")

    if not report["valid"] or (args.strict and report["warnings"]):
        sys.exit(1)


if __name__ == "__main__":
    main()
