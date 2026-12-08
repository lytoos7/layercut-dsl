#!/usr/bin/env python3
"""
render_layercut.py (v1.1.0): Bounded-memory multi-core CLI renderer for LayerCut DSL.
Supports:
- Dual backends: `--backend pillow` (fast tight-bbox raster, default) or `--backend resvg`
  (compiles YAML -> SVG via svg_compiler.py and rasterizes via `resvg`), or `--backend auto`.
- Direct vector `--export-svg <frame.svg|svg_dir/>` without needing FFmpeg or resvg.
- .mp4 export via zero-temp-file FFmpeg rawvideo pipe with --audio-fit (pad|trim|shortest).
- Compact .gif animated preview export using shared adaptive palette quantization.
- .png single poster frame export (--frame <seconds>) & PNG sequences.
- Scene-aligned bounded-memory parallel multi-core rendering (--workers N).
- --cue-sheet cues.json & --doctor environment diagnostics.
"""

import argparse
from collections import deque
from concurrent.futures import ProcessPoolExecutor
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from PIL import Image

# Bootstrap: sibling modules must be importable even when this file is
# imported (not run as a script) or re-imported by a multiprocessing
# `spawn` worker (default on macOS/Windows), where the caller's runtime
# sys.path mutations are not inherited.
_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from dsl_parser import load_dsl_file
from layercut_engine import LayerCutRenderer
from svg_compiler import LayerCutSVGCompiler, svg_feature_warnings
from validate_dsl import validate_dsl

_WORKER_RENDERER: LayerCutRenderer | None = None
_WORKER_SVG: LayerCutSVGCompiler | None = None
_WORKER_BACKEND: str = "pillow"
_WORKER_SAFEZONE: bool = False


_CAIROSVG_MODULE = None
_CAIROSVG_CHECKED = False


def _get_cairosvg():
    """Return the optional in-process CairoSVG module, or None when absent."""
    global _CAIROSVG_MODULE, _CAIROSVG_CHECKED
    if not _CAIROSVG_CHECKED:
        _CAIROSVG_CHECKED = True
        try:
            import cairosvg  # type: ignore
            _CAIROSVG_MODULE = cairosvg
        except Exception:
            _CAIROSVG_MODULE = None
    return _CAIROSVG_MODULE


def rasterize_svg_via_resvg(svg_text: str, width: int, height: int) -> Image.Image:
    """
    Rasterize an SVG string into an RGB PIL Image.

    Prefers the in-process CairoSVG renderer when installed (no subprocess
    or temp files per frame); otherwise falls back to the external `resvg`
    binary, which costs one subprocess per frame.
    """
    cairosvg = _get_cairosvg()
    if cairosvg is not None:
        png_bytes = cairosvg.svg2png(bytestring=svg_text.encode("utf-8"),
                                     output_width=width, output_height=height)
        with Image.open(io.BytesIO(png_bytes)) as im:
            return im.convert("RGB")
    resvg = shutil.which("resvg")
    if not resvg:
        raise RuntimeError("`resvg` binary not found on PATH and CairoSVG is not installed. "
                           "Install CairoSVG (`pip install cairosvg`), install resvg, or use `--backend pillow`.")
    with tempfile.TemporaryDirectory() as td:
        in_svg = Path(td) / "frame.svg"
        out_png = Path(td) / "frame.png"
        in_svg.write_text(svg_text, encoding="utf-8")
        proc = subprocess.run([resvg, str(in_svg), str(out_png), "--width", str(width), "--height", str(height)],
                              capture_output=True, text=True)
        if proc.returncode != 0 or not out_png.exists():
            raise RuntimeError(f"resvg failed (exit {proc.returncode}): {proc.stderr.strip()}")
        with Image.open(out_png) as im:
            return im.convert("RGB")


def _init_worker(storyboard: dict, storyboard_dir_str: str, proxy_scale: float, show_safezone: bool, backend: str):
    global _WORKER_RENDERER, _WORKER_SVG, _WORKER_BACKEND, _WORKER_SAFEZONE
    _WORKER_BACKEND = backend
    _WORKER_SAFEZONE = show_safezone
    _WORKER_RENDERER = LayerCutRenderer(storyboard, storyboard_dir=Path(storyboard_dir_str), proxy_scale=proxy_scale)
    _WORKER_SVG = LayerCutSVGCompiler(storyboard, proxy_scale=proxy_scale, storyboard_dir=Path(storyboard_dir_str)) if backend == "resvg" else None


def _render_chunk_bytes(frame_indices: list[int]) -> list[tuple[int, bytes]]:
    assert _WORKER_RENDERER is not None
    out = []
    for idx in frame_indices:
        if _WORKER_BACKEND == "resvg" and _WORKER_SVG is not None:
            svg_txt = _WORKER_SVG.compile_frame_svg(idx)
            img = rasterize_svg_via_resvg(svg_txt, _WORKER_RENDERER.width, _WORKER_RENDERER.height)
            if _WORKER_SAFEZONE:
                _WORKER_RENDERER._draw_safezone_overlay(img)
        else:
            img = _WORKER_RENDERER.render_frame(idx, show_safezone=_WORKER_SAFEZONE)
        out.append((idx, img.tobytes()))
    return out


def build_scene_aligned_chunks(renderer: LayerCutRenderer, workers: int, max_chunk_frames: int | None = None) -> list[list[int]]:
    """
    Partition frames contiguously along scene boundaries while capping IPC memory
    per chunk (~38 MB/chunk -> <= 6 frames at 1080p, <= 16 frames at proxy resolution).
    """
    if max_chunk_frames is None:
        frame_bytes = renderer.width * renderer.height * 3
        max_chunk_frames = max(4, min(16, int((38 * 1024 * 1024) // max(1, frame_bytes))))

    total = renderer.total_frames
    scene_buckets: list[list[int]] = [[] for _ in range(len(renderer.scene_timings))]
    for fidx in range(total):
        t = min(renderer.total_duration - 1e-6, max(0.0, fidx / renderer.fps))
        s_idx = len(renderer.scene_timings) - 1
        for i, (s_start, s_end, _) in enumerate(renderer.scene_timings):
            if s_start <= t < s_end:
                s_idx = i
                break
        scene_buckets[s_idx].append(fidx)

    chunks: list[list[int]] = []
    target_cap = max_chunk_frames
    if len(scene_buckets) < workers and total > workers * 4:
        target_cap = max(4, min(max_chunk_frames, (total + workers - 1) // workers))

    for bucket in scene_buckets:
        if not bucket:
            continue
        for start in range(0, len(bucket), target_cap):
            chunks.append(bucket[start:start + target_cap])
    return chunks


def _svg_rasterizer_available() -> bool:
    return _get_cairosvg() is not None or shutil.which("resvg") is not None


def resolve_backend(requested: str) -> str:
    if requested == "pillow":
        return "pillow"
    if requested == "resvg":
        if not _svg_rasterizer_available():
            raise RuntimeError("`--backend resvg` requested, but neither CairoSVG nor the `resvg` binary is available. "
                               "Install one of them (`pip install cairosvg` or the resvg binary), or use `--backend pillow`.")
        return "resvg"
    # auto: prefer the SVG backend when a rasterizer is available, otherwise Pillow
    return "resvg" if _svg_rasterizer_available() else "pillow"


def iter_rendered_frames_bytes(
    storyboard: dict,
    storyboard_dir: Path,
    proxy_scale: float,
    show_safezone: bool,
    workers: int,
    renderer: LayerCutRenderer,
    backend: str = "pillow",
):
    """Yield (frame_idx, rgb24_bytes) in strict frame order with scene-aligned low-RAM chunking."""
    total = renderer.total_frames
    svg_comp = LayerCutSVGCompiler(storyboard, proxy_scale=proxy_scale, storyboard_dir=storyboard_dir) if backend == "resvg" else None

    def render_one(i: int) -> bytes:
        # Single frame-rendering path shared by every branch below, so the
        # requested backend is honoured identically regardless of chunking.
        if backend == "resvg" and svg_comp is not None:
            img = rasterize_svg_via_resvg(svg_comp.compile_frame_svg(i), renderer.width, renderer.height)
            if show_safezone:
                renderer._draw_safezone_overlay(img)
        else:
            img = renderer.render_frame(i, show_safezone=show_safezone)
        return img.tobytes()

    if workers <= 1 or total < 16:
        for i in range(total):
            yield i, render_one(i)
        return

    chunks = build_scene_aligned_chunks(renderer, workers=workers)
    n_workers = min(workers, len(chunks))
    if n_workers <= 1:
        # Single scene-aligned chunk: fall back to sequential rendering but
        # keep the requested backend (previously this silently used Pillow).
        for i in range(total):
            yield i, render_one(i)
        return

    max_in_flight = n_workers

    with ProcessPoolExecutor(
        max_workers=n_workers,
        initializer=_init_worker,
        initargs=(storyboard, str(storyboard_dir), proxy_scale, show_safezone, backend),
    ) as pool:
        pending = deque()
        chunk_iter = iter(chunks)
        for _ in range(min(max_in_flight, len(chunks))):
            pending.append(pool.submit(_render_chunk_bytes, next(chunk_iter)))

        while pending:
            fut = pending.popleft()
            chunk_result = fut.result()
            try:
                nxt_chunk = next(chunk_iter)
                pending.append(pool.submit(_render_chunk_bytes, nxt_chunk))
            except StopIteration:
                pass
            for idx, raw_bytes in chunk_result:
                yield idx, raw_bytes


def run_doctor() -> dict:
    try:
        import PIL
        pil_ver = PIL.__version__
    except ImportError:
        pil_ver = None

    try:
        import yaml  # type: ignore
        yaml_backend = f"PyYAML {getattr(yaml, '__version__', 'installed')}"
    except ImportError:
        yaml_backend = "built-in stdlib YAML parser (zero extra dependencies)"

    ffmpeg = shutil.which("ffmpeg")
    resvg = shutil.which("resvg")
    cairosvg_mod = _get_cairosvg()
    return {
        "version": "1.1.0",
        "python": sys.version.split()[0],
        "cpu_cores": os.cpu_count() or 1,
        "yaml_parser": yaml_backend,
        "pillow": pil_ver or "missing (required: `pip install Pillow`)",
        "cairosvg": "installed (in-process SVG rasterization)" if cairosvg_mod is not None else "missing (optional: `pip install cairosvg` for fast in-process `--backend resvg`)",
        "resvg": resvg or "missing (optional: install resvg for `--backend resvg` SVG rasterization; `--export-svg` and `--backend pillow` work without it)",
        "ffmpeg": ffmpeg or "missing (optional: required for .mp4 export; .svg, .gif, and .png work without FFmpeg)",
        "ready_for_svg_gif_png": pil_ver is not None,
        "ready_for_mp4": bool(pil_ver and ffmpeg),
    }


def build_ffmpeg_pipe_cmd(
    width: int,
    height: int,
    fps: int,
    out_path: Path,
    duration_s: float | None = None,
    audio_path: Path | None = None,
    audio_fit: str = "pad",
    crf: int = 18,
) -> list[str]:
    cmd = [
        "ffmpeg", "-y",
        "-f", "rawvideo",
        "-vcodec", "rawvideo",
        "-pix_fmt", "rgb24",
        "-s", f"{width}x{height}",
        "-r", str(fps),
        "-i", "-",
    ]
    if audio_path is not None:
        cmd.extend(["-i", str(audio_path)])

    cmd.extend([
        "-c:v", "libx264",
        "-preset", "medium",
        "-crf", str(crf),
        "-pix_fmt", "yuv420p",
    ])

    if audio_path is not None:
        if audio_fit == "pad":
            cmd.extend(["-af", "apad", "-c:a", "aac", "-b:a", "192k"])
            if duration_s is not None and duration_s > 0:
                cmd.extend(["-t", f"{duration_s:.3f}"])
            else:
                cmd.append("-shortest")
        elif audio_fit == "trim":
            cmd.extend(["-c:a", "aac", "-b:a", "192k"])
            if duration_s is not None and duration_s > 0:
                cmd.extend(["-t", f"{duration_s:.3f}"])
        else:
            cmd.extend(["-c:a", "aac", "-b:a", "192k", "-shortest"])

    cmd.extend(["-movflags", "+faststart", str(out_path)])
    return cmd


def _run_ffmpeg_pipe(cmd: list[str], frames) -> tuple[int, bool, str]:
    """
    Stream raw RGB frames into FFmpeg's stdin and collect its output.

    Returns (returncode, broken_pipe, stderr_text). stderr is drained on a
    background thread while frames are written: reading it only after all
    frames are written deadlocks once FFmpeg fills the stderr pipe buffer.
    A BrokenPipeError while writing means FFmpeg closed its input early
    (e.g. `--audio-fit shortest` with a shorter audio track); feeding stops
    cleanly and the caller decides based on the return code.
    """
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None
    stderr_chunks: list[bytes] = []

    def _drain_stderr():
        try:
            data = proc.stderr.read() if proc.stderr else b""
            if data:
                stderr_chunks.append(data)
        except Exception:
            pass

    drain_thread = threading.Thread(target=_drain_stderr, daemon=True)
    drain_thread.start()
    broken_pipe = False
    try:
        for raw in frames:
            try:
                proc.stdin.write(raw)
            except BrokenPipeError:
                broken_pipe = True
                break
    finally:
        try:
            proc.stdin.close()
        except BrokenPipeError:
            broken_pipe = True
    ret = proc.wait()
    drain_thread.join(timeout=10)
    stderr_out = b"".join(stderr_chunks).decode("utf-8", errors="ignore")
    return ret, broken_pipe, stderr_out


def save_compact_gif(frames: list[Image.Image], out_path: Path, fps: int, colors: int = 96, dither: bool = False):
    if not frames:
        raise ValueError("Cannot save GIF with zero frames.")
    colors = max(16, min(256, int(colors)))
    n = len(frames)
    sample_indices = sorted({min(n - 1, int(round(i * (n - 1) / max(1, min(3, n - 1))))) for i in range(min(4, n))})
    w, h = frames[0].size
    atlas = Image.new("RGB", (w * len(sample_indices), h))
    for k, idx in enumerate(sample_indices):
        atlas.paste(frames[idx], (k * w, 0))
    shared_palette = atlas.quantize(colors=colors, method=Image.Quantize.MEDIANCUT)

    dither_mode = Image.Dither.FLOYDSTEINBERG if dither else Image.Dither.NONE
    p_frames = [fr.quantize(palette=shared_palette, dither=dither_mode) for fr in frames]

    out_path.parent.mkdir(parents=True, exist_ok=True)
    frame_ms = max(20, int(round(1000 / max(1, fps))))
    p_frames[0].save(
        out_path,
        save_all=True,
        append_images=p_frames[1:],
        duration=frame_ms,
        loop=0,
        optimize=True,
    )


def main():
    parser = argparse.ArgumentParser(description="Render a LayerCut DSL 2.5D flat cinematic parallax video or vector SVG.")
    parser.add_argument("storyboard", nargs="?", help="Path to storyboard.yaml, .yml, or .json")
    parser.add_argument("--out", "-o", help="Output path: .mp4, .gif, .png (with --frame), .svg, or directory")
    parser.add_argument("--export-svg", metavar="SVG_OR_DIR", help="Compile storyboard frame(s) directly to standalone vector SVG")
    parser.add_argument("--backend", choices=["pillow", "resvg", "auto"], default="pillow",
                        help="Rasterization backend: pillow (default fast engine), resvg (SVG->resvg), or auto")
    parser.add_argument("--proxy", type=float, default=1.0, help="Resolution scale factor, e.g., 0.5 for fast preview (default: 1.0)")
    parser.add_argument("--workers", "-j", type=int, default=1, help="Parallel CPU worker processes (default: 1; try 2-4 for long renders)")
    parser.add_argument("--frame", type=float, default=None, help="Render a single frame at timestamp (seconds) as PNG or SVG")
    parser.add_argument("--audio", help="Optional audio file (.mp3/.wav/.aac) to mux into .mp4 output")
    parser.add_argument("--audio-fit", choices=["pad", "trim", "shortest"], default="pad",
                        help="How to align audio duration to video length: pad (default), trim, or shortest")
    parser.add_argument("--gif-colors", type=int, default=96, help="Shared palette size for compact .gif export (16-256, default: 96)")
    parser.add_argument("--gif-dither", action="store_true", help="Enable dithering for .gif export")
    parser.add_argument("--gif-stride", type=int, default=1, help="Keep every Nth frame for compact GIF preview (default: 1)")
    parser.add_argument("--crf", type=int, default=18, help="FFmpeg H.264 CRF quality (default: 18)")
    parser.add_argument("--show-safezone", action="store_true", help="Overlay safe-zone / canvas-bounds guide")
    parser.add_argument("--cue-sheet", metavar="OUT_JSON", help="Export timestamped SFX spotting cue sheet JSON")
    parser.add_argument("--skip-validate", action="store_true", help="Skip pre-render validation checks")
    parser.add_argument("--doctor", action="store_true", help="Check local dependencies (Python, Pillow, YAML, resvg, FFmpeg)")
    args = parser.parse_args()

    if args.doctor:
        info = run_doctor()
        print("# LayerCut DSL Doctor")
        for k, v in info.items():
            print(f"- **{k}**: {v}")
        return

    if not args.storyboard or (not args.out and not args.export_svg):
        parser.error("Provide <storyboard.yaml|.json> and --out <path> or --export-svg <path> (or run --doctor).")

    sb_path = Path(args.storyboard)
    if not sb_path.exists():
        print(f"Error: Storyboard not found: {sb_path}", file=sys.stderr)
        sys.exit(2)

    storyboard = load_dsl_file(sb_path)

    if not args.skip_validate:
        val = validate_dsl(storyboard, storyboard_dir=sb_path.parent)
        if not val["valid"]:
            print("DSL validation failed with errors:", file=sys.stderr)
            for e in val["errors"]:
                print(f" - [{e['rule']}] {e['detail']}", file=sys.stderr)
            sys.exit(1)
        if val["warnings"]:
            print(f"Validation warnings ({len(val['warnings'])}):")
            for w in val["warnings"]:
                print(f" - [WARN] {w['rule']}: {w['detail']}")

    t0 = time.time()

    # Mode 0: Vector SVG export (--export-svg or --out foo.svg)
    svg_target = args.export_svg or (args.out if args.out and Path(args.out).suffix.lower() == ".svg" else None)
    if svg_target:
        svg_p = Path(svg_target)
        comp = LayerCutSVGCompiler(storyboard, proxy_scale=args.proxy, storyboard_dir=sb_path.parent)
        if args.frame is not None or svg_p.suffix.lower() == ".svg":
            ts = args.frame if args.frame is not None else min(1.0, comp.total_duration * 0.5)
            fidx = max(0, min(comp.total_frames - 1, int(round(ts * comp.fps))))
            svg_p.parent.mkdir(parents=True, exist_ok=True)
            svg_p.write_text(comp.compile_frame_svg(fidx), encoding="utf-8")
            print(f"Compiled SVG frame #{fidx} (t={ts:.2f}s) -> {svg_p} ({comp.width}x{comp.height}) in {time.time() - t0:.2f}s")
        else:
            svg_p.mkdir(parents=True, exist_ok=True)
            for i in range(comp.total_frames):
                (svg_p / f"frame_{i:05d}.svg").write_text(comp.compile_frame_svg(i), encoding="utf-8")
            print(f"Compiled {comp.total_frames} SVG frames -> {svg_p}/ ({comp.width}x{comp.height}) in {time.time() - t0:.2f}s")
        for note in svg_feature_warnings(storyboard) + comp.warnings:
            print(f" - [SVG NOTE] {note}")
        if not args.out or Path(args.out).suffix.lower() == ".svg":
            return

    backend = resolve_backend(args.backend)
    if args.backend == "auto":
        print(f"Backend 'auto' resolved to '{backend}'" + (" (SVG rasterization; see SVG backend notes in SKILL.md)." if backend == "resvg" else "."))
    if backend == "resvg":
        for note in svg_feature_warnings(storyboard):
            print(f" - [SVG NOTE] {note}")
    renderer = LayerCutRenderer(storyboard, storyboard_dir=sb_path.parent, proxy_scale=args.proxy)
    out_path = Path(args.out)
    workers = max(1, int(args.workers))

    if args.cue_sheet:
        cs_path = Path(args.cue_sheet)
        cs_path.parent.mkdir(parents=True, exist_ok=True)
        cues = renderer.export_cue_sheet()
        cs_path.write_text(json.dumps({"fps": renderer.fps, "duration_s": renderer.total_duration, "cues": cues}, indent=2), encoding="utf-8")
        print(f"SFX cue sheet exported ({len(cues)} cues): {cs_path}")

    if args.frame is not None or out_path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
        ts = args.frame if args.frame is not None else min(1.0, renderer.total_duration * 0.5)
        fidx = max(0, min(renderer.total_frames - 1, int(round(ts * renderer.fps))))
        if backend == "resvg":
            svg_txt = LayerCutSVGCompiler(storyboard, proxy_scale=args.proxy, storyboard_dir=sb_path.parent).compile_frame_svg(fidx)
            img = rasterize_svg_via_resvg(svg_txt, renderer.width, renderer.height)
            if args.show_safezone:
                renderer._draw_safezone_overlay(img)
        else:
            img = renderer.render_frame(fidx, show_safezone=args.show_safezone)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(out_path)
        print(f"Rendered frame #{fidx} (t={ts:.2f}s, backend={backend}) -> {out_path} ({renderer.width}x{renderer.height}) in {time.time() - t0:.2f}s")
        return

    if out_path.suffix.lower() == ".gif":
        stride = max(1, int(args.gif_stride))
        frames = [
            Image.frombytes("RGB", (renderer.width, renderer.height), raw)
            for idx, raw in iter_rendered_frames_bytes(storyboard, sb_path.parent, args.proxy, args.show_safezone, workers, renderer, backend=backend)
            if idx % stride == 0
        ]
        eff_fps = max(1, int(round(renderer.fps / stride)))
        save_compact_gif(frames, out_path, fps=eff_fps, colors=args.gif_colors, dither=args.gif_dither)
        size_kb = out_path.stat().st_size / 1024.0
        print(f"Rendered compact GIF ({len(frames)} frames @ {eff_fps}fps, {renderer.width}x{renderer.height}, "
              f"backend={backend}, workers={workers}, {size_kb:.1f} KB) -> {out_path} in {time.time() - t0:.2f}s")
        return

    if out_path.suffix.lower() in {".mp4", ".mov", ".mkv"}:
        if not shutil.which("ffmpeg"):
            print("Error: FFmpeg is not installed on PATH. Install FFmpeg for .mp4 export, or render to .svg / .gif / PNG sequence.", file=sys.stderr)
            sys.exit(2)
        audio_p = Path(args.audio) if args.audio else None
        if audio_p and not audio_p.exists():
            print(f"Error: Audio file not found: {audio_p}", file=sys.stderr)
            sys.exit(2)

        out_path.parent.mkdir(parents=True, exist_ok=True)
        cmd = build_ffmpeg_pipe_cmd(
            renderer.width, renderer.height, renderer.fps, out_path,
            duration_s=renderer.total_duration, audio_path=audio_p, audio_fit=args.audio_fit, crf=args.crf,
        )
        frames = (raw for _, raw in iter_rendered_frames_bytes(storyboard, sb_path.parent, args.proxy, args.show_safezone, workers, renderer, backend=backend))
        ret, broken_pipe, stderr_out = _run_ffmpeg_pipe(cmd, frames)
        if ret != 0:
            print(f"FFmpeg failed (exit {ret}):\n{stderr_out[-800:]}", file=sys.stderr)
            sys.exit(ret)
        if broken_pipe:
            print("Note: FFmpeg closed its input early (audio shorter than video with --audio-fit shortest); output was finalized by FFmpeg.")
        print(f"Rendered MP4 ({renderer.total_frames} frames @ {renderer.fps}fps, {renderer.width}x{renderer.height}, "
              f"backend={backend}, workers={workers}) -> {out_path} in {time.time() - t0:.2f}s")
        return

    out_path.mkdir(parents=True, exist_ok=True)
    for idx, raw in iter_rendered_frames_bytes(storyboard, sb_path.parent, args.proxy, args.show_safezone, workers, renderer, backend=backend):
        Image.frombytes("RGB", (renderer.width, renderer.height), raw).save(out_path / f"frame_{idx:05d}.png")
    print(f"Rendered {renderer.total_frames} PNG frames (backend={backend}, workers={workers}) -> {out_path}/ ({renderer.width}x{renderer.height}) in {time.time() - t0:.2f}s")


if __name__ == "__main__":
    main()
