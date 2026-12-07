#!/usr/bin/env python3
"""
srt_to_dsl.py (v1.1.0): Convert a narration .srt subtitle file directly into
a safe-zone-compliant, parallax-animated LayerCut DSL (.yaml or .json) storyboard.
"""

import argparse
import json
import re
import sys
from pathlib import Path

# Bootstrap: sibling modules must be importable even when this file is
# imported (not run as a script) or re-imported by a multiprocessing
# `spawn` worker, where the caller's runtime sys.path mutations are absent.
_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from dsl_parser import dump_yaml_stdlib


def parse_srt_time(ts: str) -> float:
    ts = ts.strip().replace(",", ".")
    h, m, s = ts.split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def parse_srt(raw: str) -> list[dict]:
    blocks = re.split(r"\r?\n\s*\r?\n", raw.strip())
    cues = []
    for block in blocks:
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        tline = next((ln for ln in lines if "-->" in ln), None)
        if not tline:
            continue
        m = re.search(r"(\d{1,2}:\d{2}:\d{2}[,.]\d{1,3})\s*-->\s*(\d{1,2}:\d{2}:\d{2}[,.]\d{1,3})", tline)
        if not m:
            continue
        # Caption text is everything AFTER the timing line. The numeric cue
        # index sits BEFORE it, so position-based splitting keeps legitimate
        # numeric-only captions (e.g. "1945") instead of dropping them.
        tpos = lines.index(tline)
        text = " ".join(re.sub(r"<[^>]+>", "", ln) for ln in lines[tpos + 1:]).strip()
        if text:
            cues.append({"start": parse_srt_time(m.group(1)), "end": parse_srt_time(m.group(2)), "text": text})
    return cues


def convert_srt_to_dsl(
    cues: list[dict],
    title: str = "Cinematic Parallax Story",
    palette: str = "nusantara-gold",
    fps: int = 24,
    width: int = 1080,
    height: int = 1920,
) -> dict:
    if not cues:
        raise ValueError("No valid subtitle cues found in SRT.")

    is_vertical = height > width
    arch_cycle = ["ships", "temples", "fortress", "pyramids", "arches", "skyline"]
    fg_cycle = ["palms", "hills", "pillars", "grass", "archway"]
    particle_cycle = ["dust", "birds", "embers", "stars"]
    transitions = ["cut", "crossfade", "wipe_left", "dip_to_black"]

    scenes = []
    for idx, cue in enumerate(cues):
        # Scenes are sequential, so anchor scene boundaries to the narration
        # timeline itself: the first scene starts at t=0 (any intro silence
        # before cue 1 becomes part of scene 1), each scene runs until the
        # next cue starts, and no minimum-duration clamp is applied — clamping
        # short cues would cumulatively drift scenes away from the audio.
        scene_start = 0.0 if idx == 0 else cue["start"]
        if idx + 1 < len(cues) and cues[idx + 1]["start"] > scene_start:
            scene_end = cues[idx + 1]["start"]
        else:
            scene_end = cue["end"]
        dur = round(max(0.1, scene_end - scene_start), 2)
        caption_start = round(cue["start"] - scene_start, 2)
        pan_dir = 1.0 if idx % 2 == 0 else -1.0

        layers = [
            {"type": "sky_gradient"},
            {"type": "celestial", "variant": "sun" if idx % 3 != 2 else "moon", "x": 0.46 if is_vertical else 0.50, "y": 0.34, "radius": 0.13, "depth": 0.08},
            {"type": "mountains", "y": 0.64, "height": 0.22, "ridges": 2, "haze": 0.32, "depth": 0.26, "seed": 100 + idx * 17},
        ]

        arch = arch_cycle[idx % len(arch_cycle)]
        if arch == "ships":
            layers.append({"type": "ocean", "y": 0.66, "depth": 0.48, "waves": True})
            layers.append({"type": "architecture", "variant": "ships", "y": 0.67, "count": 2, "depth": 0.68, "bob": True})
        else:
            layers.append({"type": "architecture", "variant": arch, "y": 0.69, "scale": 0.95, "haze": 0.12, "depth": 0.62, "seed": 200 + idx * 23})

        layers.append({"type": "foreground_frame", "variant": fg_cycle[idx % len(fg_cycle)], "depth": 1.22, "seed": 300 + idx})
        layers.append({"type": "particles", "variant": particle_cycle[idx % len(particle_cycle)], "count": 28, "depth": 0.95})

        if idx == 0:
            layers.append({
                "type": "title_card",
                "x": 0.43 if is_vertical else 0.50,
                "y": 0.28 if is_vertical else 0.36,
                "kicker": "DOCUMENTARY SHORT",
                "title": title.upper()[:34],
                "subtitle": cue["text"] if len(cue["text"]) <= 68 else cue["text"][:65] + "...",
                "font_size": 0.036 if is_vertical else 0.060,
                "start": caption_start,
                "enter": "slide_up",
            })
        else:
            layers.append({
                "type": "caption_bar",
                "x": 0.43 if is_vertical else 0.50,
                "y": (0.24 if arch == "temples" else 0.60) if is_vertical else 0.82,
                "w": 0.72 if is_vertical else 0.74,
                "h": 0.14 if is_vertical else 0.16,
                "text": cue["text"],
                "font_size": 0.021 if is_vertical else 0.030,
                "start": round(caption_start + 0.05, 2),
                "enter": "fade",
            })

        scenes.append({
            "id": f"scene_{idx + 1:02d}",
            "duration": dur,
            "transition": "cut" if idx == 0 else transitions[idx % len(transitions)],
            "camera": {
                "pan_x": [round(-0.035 * pan_dir, 3), round(0.035 * pan_dir, 3)],
                "pan_y": [0.008, -0.008],
                "zoom": [1.0, 1.09],
                "easing": "ease_in_out",
            },
            "layers": layers,
        })

    return {
        "title": title,
        "width": width,
        "height": height,
        "fps": fps,
        "palette": palette,
        "seed": 1453,
        "vignette": 0.32,
        "letterbox": False,
        "scenes": scenes,
    }


def main():
    parser = argparse.ArgumentParser(description="Convert an .srt subtitle file into a LayerCut DSL storyboard (.yaml or .json).")
    parser.add_argument("srt", help="Input .srt subtitle file")
    parser.add_argument("--out", "-o", required=True, help="Output .yaml, .yml, or .json path")
    parser.add_argument("--palette", default="nusantara-gold", help="Palette name (default: nusantara-gold)")
    parser.add_argument("--fps", type=int, default=24, help="Frames per second (default: 24)")
    parser.add_argument("--format", choices=["9:16", "16:9"], default="9:16", help="Canvas aspect ratio (default: 9:16)")
    args = parser.parse_args()

    srt_path = Path(args.srt)
    if not srt_path.exists():
        print(f"Error: File not found: {srt_path}", file=sys.stderr)
        sys.exit(2)

    cues = parse_srt(srt_path.read_text(encoding="utf-8-sig", errors="ignore"))
    w, h = (1080, 1920) if args.format == "9:16" else (1920, 1080)
    sb = convert_srt_to_dsl(cues, title=srt_path.stem.replace("_", " "), palette=args.palette, fps=args.fps, width=w, height=h)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.suffix.lower() == ".json":
        out_path.write_text(json.dumps(sb, indent=2) + "\n", encoding="utf-8")
    else:
        out_path.write_text(dump_yaml_stdlib(sb) + "\n", encoding="utf-8")
    print(f"Generated LayerCut DSL storyboard ({len(sb['scenes'])} scenes, {w}x{h} @ {args.fps}fps) -> {out_path}")


if __name__ == "__main__":
    main()
