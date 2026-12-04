#!/usr/bin/env python3
"""
Zero-dependency WAV cinematic drone & transition swell generator for LayerCut DSL.
Allows testing MP4 + WAV audio muxing locally and in CI without external downloads.
"""

import argparse
import math
import struct
import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "skills/layercut-dsl/scripts"))
from dsl_parser import load_dsl_file


def generate_cinematic_wav(out_path: Path, duration_s: float = 4.0, scene_times: list[float] | None = None, sample_rate: int = 44100):
    n_samples = max(1, int(round(duration_s * sample_rate)))
    hits = scene_times or []
    buf = bytearray(n_samples * 2)

    for i in range(n_samples):
        t = i / sample_rate
        env = min(1.0, t / 0.40) * min(1.0, max(0.0, (duration_s - t) / 0.45))
        # Deep cinematic fifths drone (D2 + A2 + F#3 warm harmonic swell)
        lfo = 0.75 + 0.25 * math.sin(2.0 * math.pi * 0.22 * t)
        drone = (
            0.12 * math.sin(2.0 * math.pi * 73.42 * t)
            + 0.08 * math.sin(2.0 * math.pi * 110.00 * t)
            + 0.04 * math.sin(2.0 * math.pi * 185.00 * t) * lfo
        ) * env

        boom = 0.0
        for ht in hits:
            dt = t - ht
            if 0.0 <= dt < 0.35:
                boom += 0.24 * math.exp(-dt * 9.0) * math.sin(2.0 * math.pi * (88.0 - dt * 90.0) * dt)

        val = max(-0.92, min(0.92, drone + boom))
        struct.pack_into("<h", buf, i * 2, int(val * 32767))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(buf)


def main():
    parser = argparse.ArgumentParser(description="Generate a zero-dependency cinematic WAV soundtrack for a LayerCut storyboard.")
    parser.add_argument("--storyboard", help="Optional storyboard.yaml/.json to match total duration & scene hits")
    parser.add_argument("--duration", type=float, default=4.0, help="Duration in seconds if --storyboard is omitted")
    parser.add_argument("--out", "-o", required=True, help="Output .wav file")
    args = parser.parse_args()

    dur = args.duration
    hits = []
    if args.storyboard:
        sb = load_dsl_file(Path(args.storyboard))
        cursor = 0.0
        for sc in sb.get("scenes", []):
            hits.append(cursor)
            cursor += float(sc.get("duration", 4.0))
        dur = cursor

    generate_cinematic_wav(Path(args.out), duration_s=dur, scene_times=hits)
    print(f"Generated cinematic WAV ({dur:.2f}s, {len(hits)} scene hits) -> {args.out}")


if __name__ == "__main__":
    main()
