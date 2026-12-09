import json
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import xml.etree.ElementTree as ET
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "skills/layercut-dsl/scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import dsl_parser as parser
import layercut_engine as engine
import svg_compiler as svgcomp
import validate_dsl as validator
import render_layercut as cli
import srt_to_dsl as srt_conv


class TestYAMLParserAndPalettes(unittest.TestCase):
    def test_stdlib_yaml_parser_handles_nested_maps_lists_inline_arrays_and_comments(self):
        sample = """
        # Comment line
        title: "Test: 2.5D #Video"
        width: 1080
        letterbox: false
        camera:
          pan_x: [-0.04, 0.04]
          zoom: [1.0, 1.12]
        scenes:
          - id: s1
            duration: 3.5
            layers:
              - type: sky_gradient
              - type: celestial
                variant: sun
                radius: 0.14
        """
        data = parser.parse_yaml_stdlib(sample)
        self.assertEqual(data["title"], "Test: 2.5D #Video")
        self.assertEqual(data["width"], 1080)
        self.assertFalse(data["letterbox"])
        self.assertEqual(data["camera"]["pan_x"], [-0.04, 0.04])
        self.assertEqual(data["scenes"][0]["layers"][1]["variant"], "sun")

    def test_roundtrip_yaml_dump_and_parse(self):
        orig = parser.load_dsl_file(ROOT / "examples/wide_diorama_16x9.yaml")
        dumped = parser.dump_yaml_stdlib(orig)
        reparsed = parser.parse_yaml_stdlib(dumped)
        self.assertEqual(orig["title"], reparsed["title"])
        self.assertEqual(orig["scenes"][0]["camera"], reparsed["scenes"][0]["camera"])
        self.assertEqual(len(orig["scenes"][0]["layers"]), len(reparsed["scenes"][0]["layers"]))


class TestDSLValidator(unittest.TestCase):
    def test_all_example_storyboards_validate_strictly_zero_warnings(self):
        for fname in (
            "examples/nusantara_spice_route_30s.yaml",
            "examples/reel_parallax_preview.yaml",
            "examples/wide_diorama_16x9.yaml",
        ):
            p = ROOT / fname
            sb = parser.load_dsl_file(p)
            rep = validator.validate_dsl(sb, storyboard_dir=p.parent)
            self.assertTrue(rep["valid"], f"{fname} invalid: {rep['errors']}")
            self.assertEqual(rep["warnings"], [], f"{fname} warnings: {rep['warnings']}")

    def test_examples_pass_strictly_with_ubuntu_ci_dejavu_fonts(self):
        ds = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
        dsr = Path("/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf")
        dm = Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf")
        if not (ds.exists() and dsr.exists() and dm.exists()):
            self.skipTest("DejaVu bold fonts not installed on host")
        saved = dict(engine._RESOLVED_FONT_PATHS)
        try:
            engine._FONT_CACHE.clear()
            engine._RESOLVED_FONT_PATHS.update({"sans_bold": str(ds), "serif_bold": str(dsr), "mono_bold": str(dm)})
            for fname in (
                "examples/nusantara_spice_route_30s.yaml",
                "examples/reel_parallax_preview.yaml",
                "examples/wide_diorama_16x9.yaml",
            ):
                p = ROOT / fname
                rep = validator.validate_dsl(parser.load_dsl_file(p), storyboard_dir=p.parent)
                self.assertTrue(rep["valid"], f"{fname} invalid with DejaVu: {rep['errors']}")
                self.assertEqual(rep["warnings"], [], f"{fname} warnings with DejaVu: {rep['warnings']}")
        finally:
            engine._FONT_CACHE.clear()
            engine._RESOLVED_FONT_PATHS.clear()
            engine._RESOLVED_FONT_PATHS.update(saved)

    def test_bad_coords_never_silently_skip_checks(self):
        """Regression test: bad coords must still run non-geometric checks AND emit explicit skipped_checks."""
        bad = {
            "width": 1080, "height": 1920, "fps": 24, "palette": "nusantara-gold",
            "scenes": [{
                "id": "s1", "duration": 3.0,
                "layers": [
                    {"type": "caption_bar", "x": 540, "y": 1500, "w": 800, "h": 200, "enter": "bogus_enter", "text": "Pixels!"}
                ]
            }]
        }
        rep = validator.validate_dsl(bad)
        self.assertFalse(rep["valid"])
        err_rules = {e["rule"] for e in rep["errors"]}
        warn_rules = {w["rule"] for w in rep["warnings"]}
        # Both coordinate errors AND non-geometric enter-animation error must be reported!
        self.assertIn("coordinate-out-of-range", err_rules)
        self.assertIn("unknown-enter-animation", err_rules)
        # Skipped geometric checks must be explicitly declared!
        self.assertIn("checks-skipped-due-to-coord-error", warn_rules)
        self.assertEqual(len(rep["skipped_checks"]), 1)
        self.assertIn("safe-zone", rep["skipped_checks"][0]["skipped"])

    def test_catches_ui_layer_overlap_and_respects_allow_overlap(self):
        sb = {
            "width": 1080, "height": 1920, "fps": 24, "palette": "nusantara-gold",
            "scenes": [{
                "id": "s1", "duration": 3.0,
                "layers": [
                    {"type": "sky_gradient"},
                    {"type": "title_card", "x": 0.43, "y": 0.35, "title": "TITLE ONE"},
                    {"type": "stat_callout", "x": 0.43, "y": 0.35, "value": "99%", "label": "CLASH"},
                ]
            }]
        }
        rep = validator.validate_dsl(sb)
        self.assertIn("ui-layer-overlap", [w["rule"] for w in rep["warnings"]])
        sb["scenes"][0]["layers"][2]["allow_overlap"] = True
        self.assertNotIn("ui-layer-overlap", [w["rule"] for w in validator.validate_dsl(sb)["warnings"]])

    def test_landscape_uses_landscape_profile_label(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "validate_dsl.py"), str(ROOT / "examples/wide_diorama_16x9.yaml")],
            capture_output=True, text=True, check=True,
        )
        self.assertNotIn("9:16", proc.stdout)
        self.assertIn("landscape/square canvas bounds", proc.stdout)

    def test_validates_actor_layer_variants_and_motions(self):
        bad = {
            "width": 1080, "height": 1920, "fps": 24, "palette": "nusantara-gold",
            "scenes": [{
                "id": "s1", "duration": 3.0,
                "layers": [
                    {"type": "actor_layer", "variant": "alien_unknown", "motion": "teleport"}
                ]
            }]
        }
        rep = validator.validate_dsl(bad)
        self.assertFalse(rep["valid"])
        rules = {e["rule"] for e in rep["errors"]}
        self.assertIn("unknown-variant", rules)
        self.assertIn("unknown-actor-motion", rules)

    def test_flags_unreadable_font_size(self):
        sb = {
            "width": 1080, "height": 1920, "fps": 24, "palette": "nusantara-gold",
            "scenes": [{
                "id": "s1", "duration": 3.0,
                "layers": [
                    {"type": "sky_gradient"},
                    {"type": "caption_bar", "x": 0.43, "y": 0.50, "w": 0.68, "h": 0.12, "font_size": 0.011, "text": "Tiny font"}
                ]
            }]
        }
        rep = validator.validate_dsl(sb)
        self.assertIn("unreadable-font-size", [w["rule"] for w in rep["warnings"]])


class TestSVGCompilerAndResvgBackend(unittest.TestCase):
    def test_svg_compiler_outputs_valid_xml_with_parallax_motion(self):
        sb = parser.load_dsl_file(ROOT / "examples/reel_parallax_preview.yaml")
        comp = svgcomp.LayerCutSVGCompiler(sb, proxy_scale=0.5)
        svg0 = comp.compile_frame_svg(0)
        svg24 = comp.compile_frame_svg(24)
        svg70 = comp.compile_frame_svg(70)  # Scene 2 with temples + traveler actor

        root0 = ET.fromstring(svg0)
        root70 = ET.fromstring(svg70)
        self.assertEqual(root0.attrib["viewBox"], "0 0 540 960")
        self.assertEqual(root70.attrib["viewBox"], "0 0 540 960")
        self.assertNotEqual(svg0, svg24, "Parallax transforms must change across frames")
        self.assertIn("linearGradient", svg0)
        self.assertIn("polygon", svg70)

    def test_cli_export_svg_single_frame(self):
        with tempfile.TemporaryDirectory() as td:
            out_svg = Path(td) / "scene2.svg"
            subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "render_layercut.py"),
                    str(ROOT / "examples/reel_parallax_preview.yaml"),
                    "--frame", "2.8", "--proxy", "0.5", "--export-svg", str(out_svg),
                ],
                check=True, capture_output=True, text=True,
            )
            self.assertTrue(out_svg.exists())
            ET.fromstring(out_svg.read_text(encoding="utf-8"))

    def test_backend_resolution_fallback_and_resvg_error(self):
        with mock.patch.object(cli.shutil, "which", return_value=None), \
                mock.patch.object(cli, "_get_cairosvg", return_value=None):
            self.assertEqual(cli.resolve_backend("auto"), "pillow")
            with self.assertRaises(RuntimeError):
                cli.resolve_backend("resvg")
        with mock.patch.object(cli.shutil, "which", return_value="/usr/bin/resvg"):
            self.assertEqual(cli.resolve_backend("auto"), "resvg")


class TestEngineParallaxActorAndCLI(unittest.TestCase):
    def test_16_9_and_9_16_share_identical_unit_scale(self):
        sb_v = parser.load_dsl_file(ROOT / "examples/reel_parallax_preview.yaml")
        sb_h = parser.load_dsl_file(ROOT / "examples/wide_diorama_16x9.yaml")
        self.assertAlmostEqual(engine.LayerCutRenderer(sb_v).scale, 1.0, places=3)
        self.assertAlmostEqual(engine.LayerCutRenderer(sb_h).scale, 1.0, places=3)

    def test_actor_layer_animates_across_frames_and_supports_png_sprites(self):
        with tempfile.TemporaryDirectory() as td:
            sp1 = Path(td) / "walk1.png"
            sp2 = Path(td) / "walk2.png"
            Image.new("RGBA", (64, 128), (20, 20, 20, 255)).save(sp1)
            Image.new("RGBA", (64, 128), (220, 140, 40, 255)).save(sp2)
            sb = {
                "width": 540, "height": 960, "fps": 12, "palette": "desert-amber",
                "scenes": [{
                    "id": "s1", "duration": 2.0,
                    "layers": [
                        {"type": "sky_gradient"},
                        {"type": "actor_layer", "variant": "traveler", "motion": "walk_right", "x": 0.4, "y": 0.72, "depth": 0.9},
                        {"type": "actor_layer", "sprites": ["walk1.png", "walk2.png"], "motion": "walk_left", "x": 0.6, "y": 0.75, "depth": 0.95},
                    ]
                }]
            }
            rep = validator.validate_dsl(sb, storyboard_dir=Path(td))
            self.assertTrue(rep["valid"])
            r = engine.LayerCutRenderer(sb, storyboard_dir=Path(td))
            f0 = r.render_frame(0)
            f12 = r.render_frame(12)
            self.assertNotEqual(f0.tobytes(), f12.tobytes())

    def test_camera_parallax_and_tight_bbox_determinism(self):
        sb = parser.load_dsl_file(ROOT / "examples/reel_parallax_preview.yaml")
        r1 = engine.LayerCutRenderer(sb, proxy_scale=0.25)
        r2 = engine.LayerCutRenderer(sb, proxy_scale=0.25)
        f0 = r1.render_frame(0)
        f20 = r1.render_frame(20)
        f70 = r1.render_frame(70)
        self.assertNotEqual(f0.tobytes(), f20.tobytes())
        self.assertEqual(f70.tobytes(), r2.render_frame(70).tobytes())

    def test_scene_aligned_chunks_and_parallel_bit_exactness(self):
        sb_path = ROOT / "examples/reel_parallax_preview.yaml"
        sb = parser.load_dsl_file(sb_path)
        r = engine.LayerCutRenderer(sb, storyboard_dir=sb_path.parent, proxy_scale=0.25)
        chunks = cli.build_scene_aligned_chunks(r, workers=2)
        self.assertEqual([i for ch in chunks for i in ch], list(range(r.total_frames)))
        single = list(cli.iter_rendered_frames_bytes(sb, sb_path.parent, 0.25, False, 1, r))
        parallel = list(cli.iter_rendered_frames_bytes(sb, sb_path.parent, 0.25, False, 2, r))
        self.assertEqual(len(single), len(parallel))
        self.assertEqual(single[0], parallel[0])
        self.assertEqual(single[48], parallel[48])
        self.assertEqual(single[-1], parallel[-1])

    def test_cli_renders_compact_gif_poster_and_cuesheet(self):
        with tempfile.TemporaryDirectory() as td:
            out_gif = Path(td) / "preview.gif"
            out_png = Path(td) / "poster.png"
            out_cues = Path(td) / "cues.json"
            subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "render_layercut.py"),
                    str(ROOT / "examples/reel_parallax_preview.yaml"),
                    "--out", str(out_gif),
                    "--proxy", "0.25", "--workers", "2", "--gif-stride", "2",
                    "--cue-sheet", str(out_cues),
                ],
                check=True, capture_output=True, text=True,
            )
            self.assertTrue(out_gif.exists())
            self.assertTrue(out_cues.exists())
            with Image.open(out_gif) as gim:
                self.assertGreater(getattr(gim, "n_frames", 1), 15)

            subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "render_layercut.py"),
                    str(ROOT / "examples/reel_parallax_preview.yaml"),
                    "--frame", "2.8", "--show-safezone", "--proxy", "0.3",
                    "--out", str(out_png),
                ],
                check=True, capture_output=True, text=True,
            )
            self.assertTrue(out_png.exists())

    def test_srt_to_dsl_produces_strictly_valid_yaml(self):
        with tempfile.TemporaryDirectory() as td:
            out_yaml = Path(td) / "generated.yaml"
            subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "srt_to_dsl.py"),
                    str(ROOT / "examples/nusantara_spice_route_30s.srt"),
                    "--out", str(out_yaml),
                ],
                check=True, capture_output=True, text=True,
            )
            sb = parser.load_dsl_file(out_yaml)
            rep = validator.validate_dsl(sb)
            self.assertTrue(rep["valid"], f"Generated YAML invalid: {rep['errors']}")
            self.assertEqual(rep["warnings"], [], f"Generated YAML warnings: {rep['warnings']}")

    def test_demo_audio_generator_creates_valid_wav(self):
        with tempfile.TemporaryDirectory() as td:
            wav_p = Path(td) / "drone.wav"
            subprocess.run(
                [
                    sys.executable, str(ROOT / "examples/generate_demo_audio.py"),
                    "--storyboard", str(ROOT / "examples/reel_parallax_preview.yaml"),
                    "--out", str(wav_p),
                ],
                check=True, capture_output=True, text=True,
            )
            self.assertTrue(wav_p.exists())
            self.assertGreater(wav_p.stat().st_size, 100_000)


class TestAuditRegressionFixes(unittest.TestCase):
    def test_yaml_dumper_quotes_unsafe_strings_roundtrip(self):
        orig = {
            "dash": "- Selamat datang",
            "numeric": "1453",
            "tilde": "~",
            "reserved": "on",
            "padded": " trailing ",
            "quoted": "'single'",
            "plain": "Jalur Rempah",
        }
        reparsed = parser.parse_yaml_stdlib(parser.dump_yaml_stdlib(orig))
        self.assertEqual(reparsed, orig)

    def test_stdlib_parser_yaml11_booleans_and_tight_inline_map(self):
        data = parser.parse_yaml_stdlib("a: yes\nb: off\nc: {x: 1, y: 2}\n")
        self.assertIs(data["a"], True)
        self.assertIs(data["b"], False)
        self.assertEqual(data["c"], {"x": 1, "y": 2})

    def test_srt_numeric_caption_preserved_and_intro_silence_kept(self):
        raw = (
            "1\n00:00:02,000 --> 00:00:04,000\n1945\n\n"
            "2\n00:00:04,500 --> 00:00:06,000\n- Dialog pembuka\n"
        )
        cues = srt_conv.parse_srt(raw)
        self.assertEqual(cues[0]["text"], "1945")
        self.assertEqual(cues[1]["text"], "- Dialog pembuka")
        sb = srt_conv.convert_srt_to_dsl(cues)
        total = sum(sc["duration"] for sc in sb["scenes"])
        self.assertAlmostEqual(total, 6.0, places=2)
        # First scene absorbs the 2s intro silence; title starts at the cue
        self.assertEqual(sb["scenes"][0]["layers"][-1]["start"], 2.0)

    def test_validator_survives_malformed_types(self):
        bad = {
            "width": "abc", "height": None, "fps": "fast", "palette": "nusantara-gold",
            "scenes": [
                "not-a-scene",
                {"id": "s1", "duration": "soon", "camera": {"pan_x": ["a", "b"], "zoom": "wide"},
                 "layers": ["oops", {"type": "caption_bar", "start": "x", "end": {}, "text": "Hi"}]},
            ],
        }
        rep = validator.validate_dsl(bad)
        self.assertFalse(rep["valid"])
        self.assertTrue(rep["errors"])

    def test_validator_pan_and_zoom_thresholds_match_schema(self):
        sb = {
            "width": 1920, "height": 1080, "fps": 24, "palette": "nusantara-gold",
            "scenes": [{"id": "s1", "duration": 3.0,
                        "camera": {"pan_x": [0.0, 0.20], "zoom": [1.0, 1.48]},
                        "layers": [{"type": "sky_gradient"}]}],
        }
        rules = [w["rule"] for w in validator.validate_dsl(sb)["warnings"]]
        self.assertIn("extreme-camera-pan", rules)
        self.assertIn("extreme-camera-zoom", rules)

    def test_enter_pop_produces_scale_motion(self):
        r = engine.LayerCutRenderer({
            "width": 540, "height": 960, "fps": 12, "palette": "desert-amber",
            "scenes": [{"id": "s1", "duration": 2.0, "layers": [{"type": "sky_gradient"}]}],
        })
        layer = {"type": "caption_bar", "start": 0.0, "enter": "pop", "enter_duration": 0.4}
        _, _, op_mid, scale_mid = r._compute_ui_motion(layer, 0.1, 2.0)
        _, _, op_done, scale_done = r._compute_ui_motion(layer, 1.0, 2.0)
        self.assertLess(scale_mid, 1.0)
        self.assertGreater(op_mid, 0.0)
        self.assertEqual(scale_done, 1.0)
        self.assertEqual(op_done, 1.0)

    def test_image_layer_enter_fade_starts_invisible(self):
        with tempfile.TemporaryDirectory() as td:
            plate = Path(td) / "plate.png"
            Image.new("RGBA", (80, 80), (230, 60, 40, 255)).save(plate)
            base = {
                "width": 540, "height": 960, "fps": 12, "palette": "desert-amber",
                "scenes": [{"id": "s1", "duration": 2.0, "layers": [{"type": "sky_gradient"}]}],
            }
            with_img = json.loads(json.dumps(base))
            with_img["scenes"][0]["layers"].append(
                {"type": "image_layer", "src": "plate.png", "x": 0.5, "y": 0.5, "w": 0.4,
                 "enter": "fade", "enter_duration": 0.5})
            r_base = engine.LayerCutRenderer(base, storyboard_dir=Path(td))
            r_img = engine.LayerCutRenderer(with_img, storyboard_dir=Path(td))
            # At t=0 the fade has opacity 0: frame identical to no-image frame
            self.assertEqual(r_base.render_frame(0).tobytes(), r_img.render_frame(0).tobytes())
            # After the fade completes the plate is visible
            self.assertNotEqual(r_base.render_frame(20).tobytes(), r_img.render_frame(20).tobytes())

    def test_svg_image_layer_and_actor_sprite_are_embedded(self):
        with tempfile.TemporaryDirectory() as td:
            plate = Path(td) / "plate.png"
            Image.new("RGBA", (80, 80), (230, 60, 40, 255)).save(plate)
            sb = {
                "width": 540, "height": 960, "fps": 12, "palette": "desert-amber",
                "scenes": [{"id": "s1", "duration": 2.0, "layers": [
                    {"type": "sky_gradient"},
                    {"type": "image_layer", "src": "plate.png", "x": 0.5, "y": 0.5, "w": 0.4},
                    {"type": "actor_layer", "src": "plate.png", "x": 0.4, "y": 0.8},
                    {"type": "foreground_frame", "variant": "palms"},
                    {"type": "particles", "variant": "birds", "count": 12},
                ]}],
            }
            comp = svgcomp.LayerCutSVGCompiler(sb, storyboard_dir=Path(td))
            svg = comp.compile_frame_svg(6)
            ET.fromstring(svg)
            self.assertIn("<image", svg)
            self.assertIn("data:image/png;base64,", svg)
            self.assertEqual(comp.warnings, [])

    def test_svg_transition_blends_previous_scene(self):
        sb = {
            "width": 540, "height": 960, "fps": 12, "palette": "desert-amber",
            "scenes": [
                {"id": "s1", "duration": 2.0, "layers": [{"type": "sky_gradient"}]},
                {"id": "s2", "duration": 2.0, "transition": "dip_to_black",
                 "layers": [{"type": "sky_gradient"}]},
            ],
        }
        comp = svgcomp.LayerCutSVGCompiler(sb)
        svg_mid = comp.compile_frame_svg(25)  # 0.083s into scene 2, inside dip
        ET.fromstring(svg_mid)
        self.assertIn('fill="#000000"', svg_mid)
        svg_late = comp.compile_frame_svg(40)  # after the transition window
        self.assertNotIn('fill="#000000"', svg_late)


class TestAuditRound2Fixes(unittest.TestCase):
    """Regression tests for the round-2 external audit findings (M1-M6)."""

    # ---- M1: pip install --user palette resolution -------------------------
    def test_r2_palettes_candidates_include_user_base_and_sysconfig_data(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(engine.site, "getuserbase", return_value=td):
                cands = [str(c) for c in engine._palettes_candidates()]
            self.assertIn(str(Path(td) / "layercut_dsl" / "palettes.json"), cands)

    def test_r2_resolve_palettes_path_falls_back_to_user_base(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fake_scripts = root / "site-packages"
            fake_scripts.mkdir()
            user_base = root / "userbase"
            pal_dir = user_base / "layercut_dsl"
            pal_dir.mkdir(parents=True)
            pal_file = pal_dir / "palettes.json"
            pal_file.write_text((ROOT / "skills/layercut-dsl/references/palettes.json").read_text(encoding="utf-8"), encoding="utf-8")
            with mock.patch.object(engine, "__file__", str(fake_scripts / "layercut_engine.py")), \
                    mock.patch.object(sys, "prefix", str(root / "prefix")), \
                    mock.patch.object(engine.sysconfig, "get_path", return_value=str(root / "data")), \
                    mock.patch.object(engine.site, "getuserbase", return_value=str(user_base)):
                self.assertEqual(engine._resolve_palettes_path(), pal_file)

    # ---- M2: SVG crossfade must not dip to 75% alpha -----------------------
    def test_r2_svg_crossfade_keeps_previous_scene_fully_opaque(self):
        sb = {
            "width": 540, "height": 960, "fps": 12, "palette": "desert-amber",
            "scenes": [
                {"id": "s1", "duration": 2.0, "layers": [{"type": "sky_gradient"}]},
                {"id": "s2", "duration": 2.0, "transition": "crossfade",
                 "layers": [{"type": "sky_gradient"}]},
            ],
        }
        comp = svgcomp.LayerCutSVGCompiler(sb)
        svg_mid = comp.compile_frame_svg(25)  # inside the crossfade window
        ET.fromstring(svg_mid)
        # Exactly one fading group (the incoming scene); the previous scene
        # is emitted as a plain <g> at full opacity, like Pillow's blend.
        self.assertEqual(svg_mid.count("<g opacity="), 1)
        self.assertIn("<g><rect", svg_mid)

    # ---- M3: SVG haze must be masked to the image alpha --------------------
    def _half_transparent_plate(self, td: str) -> Path:
        plate = Path(td) / "plate.png"
        img = Image.new("RGBA", (80, 80), (200, 40, 30, 255))
        alpha = img.split()[3]
        alpha.paste(0, (40, 0, 80, 80))
        img.putalpha(alpha)
        img.save(plate)
        return plate

    def test_r2_svg_image_layer_haze_is_alpha_masked(self):
        with tempfile.TemporaryDirectory() as td:
            self._half_transparent_plate(td)
            sb = {
                "width": 540, "height": 960, "fps": 12, "palette": "desert-amber",
                "scenes": [{"id": "s1", "duration": 2.0, "layers": [
                    {"type": "sky_gradient"},
                    {"type": "image_layer", "src": "plate.png", "x": 0.5, "y": 0.5, "w": 0.4, "haze": 0.4},
                ]}],
            }
            comp = svgcomp.LayerCutSVGCompiler(sb, storyboard_dir=Path(td))
            svg = comp.compile_frame_svg(6)
            ET.fromstring(svg)
            self.assertIn("<mask", svg)
            self.assertIn('mask="url(#haze_mask_', svg)

    def test_r2_svg_actor_sprite_haze_is_alpha_masked(self):
        with tempfile.TemporaryDirectory() as td:
            self._half_transparent_plate(td)
            sb = {
                "width": 540, "height": 960, "fps": 12, "palette": "desert-amber",
                "scenes": [{"id": "s1", "duration": 2.0, "layers": [
                    {"type": "sky_gradient"},
                    {"type": "actor_layer", "src": "plate.png", "x": 0.4, "y": 0.8, "haze": 0.5},
                ]}],
            }
            comp = svgcomp.LayerCutSVGCompiler(sb, storyboard_dir=Path(td))
            svg = comp.compile_frame_svg(6)
            ET.fromstring(svg)
            self.assertIn("<mask", svg)
            self.assertIn('mask="url(#haze_mask_', svg)

    # ---- M4: SKILL.md final render must use the reference backend ----------
    def test_r2_skill_md_final_render_uses_pillow_backend(self):
        text = (ROOT / "skills/layercut-dsl/SKILL.md").read_text(encoding="utf-8")
        final_lines = [ln for ln in text.splitlines() if "final_doc.mp4" in ln and "render_layercut" in ln]
        self.assertTrue(final_lines, "final MP4 command not found in SKILL.md")
        for ln in final_lines:
            self.assertIn("--backend pillow", ln)
            self.assertNotIn("--backend auto", ln)

    # ---- M5: validator gaps -------------------------------------------------
    def test_r2_validator_checks_image_layer_enter_exit_values(self):
        with tempfile.TemporaryDirectory() as td:
            self._half_transparent_plate(td)
            sb = {
                "width": 1080, "height": 1920, "fps": 24, "palette": "nusantara-gold",
                "scenes": [{"id": "s1", "duration": 3.0, "layers": [
                    {"type": "image_layer", "src": "plate.png", "enter": "bogus_enter", "exit": "bogus_exit"},
                ]}],
            }
            rep = validator.validate_dsl(sb, storyboard_dir=Path(td))
            self.assertFalse(rep["valid"])
            rules = {e["rule"] for e in rep["errors"]}
            self.assertIn("unknown-enter-animation", rules)
            self.assertIn("unknown-exit-animation", rules)

    def test_r2_validator_checks_all_timing_field_types_and_ranges(self):
        base = {"width": 1080, "height": 1920, "fps": 24, "palette": "nusantara-gold"}
        # UI layer: enter_duration wrong type, exit_duration negative
        sb = json.loads(json.dumps(base))
        sb["scenes"] = [{"id": "s1", "duration": 3.0, "layers": [
            {"type": "caption_bar", "x": 0.43, "y": 0.5, "text": "Hi",
             "enter_duration": "fast", "exit_duration": -0.5}]}]
        rules = {e["rule"] for e in validator.validate_dsl(sb)["errors"]}
        self.assertIn("invalid-layer-timing-type", rules)
        self.assertIn("invalid-layer-timing-range", rules)
        # World layer: negative enter_duration
        sb2 = json.loads(json.dumps(base))
        sb2["scenes"] = [{"id": "s1", "duration": 3.0, "layers": [
            {"type": "actor_layer", "variant": "traveler", "enter_duration": -1.0}]}]
        rules2 = {e["rule"] for e in validator.validate_dsl(sb2)["errors"]}
        self.assertIn("invalid-layer-timing-range", rules2)
        # Scene: transition_duration wrong type / non-positive / bool
        for bad_td, rule in (("slow", "invalid-transition-duration-type"),
                             (0, "invalid-transition-duration"),
                             (True, "invalid-transition-duration-type")):
            sb3 = json.loads(json.dumps(base))
            sb3["scenes"] = [{"id": "s1", "duration": 3.0, "transition": "crossfade",
                               "transition_duration": bad_td,
                               "layers": [{"type": "sky_gradient"}]}]
            rules3 = {e["rule"] for e in validator.validate_dsl(sb3)["errors"]}
            self.assertIn(rule, rules3, f"transition_duration={bad_td!r}")

    def test_r2_validator_safezone_left_and_canvas_overflow(self):
        sb = {
            "width": 1080, "height": 1920, "fps": 24, "palette": "nusantara-gold",
            "scenes": [{"id": "s1", "duration": 3.0, "layers": [
                {"type": "sky_gradient"},
                # Top-region box hanging off the left canvas edge (y2 <= 0.42
                # used to skip every horizontal check for this box)
                {"type": "caption_bar", "x": 0.02, "y": 0.20, "w": 0.30, "h": 0.10, "text": "Off left"},
                # Top-region box hanging off the right canvas edge
                {"type": "caption_bar", "x": 0.98, "y": 0.20, "w": 0.30, "h": 0.10, "text": "Off right", "start": 1.0, "end": 2.0},
                # Lower box crossing the left HUD limit
                {"type": "caption_bar", "x": 0.10, "y": 0.55, "w": 0.20, "h": 0.12, "text": "HUD left", "start": 2.0, "end": 3.0},
            ]}],
        }
        warn_rules = [w["rule"] for w in validator.validate_dsl(sb)["warnings"]]
        self.assertIn("canvas-left-overflow", warn_rules)
        self.assertIn("canvas-right-overflow", warn_rules)
        self.assertIn("safezone-left-overlap", warn_rules)

    def test_r2_title_card_unbreakable_word_reports_overflow(self):
        wide = engine.measure_ui_layer_layout(
            {"type": "title_card", "title": "X" * 60}, 540, 960)
        self.assertTrue(wide["overflows"])
        narrow = engine.measure_ui_layer_layout(
            {"type": "title_card", "title": "Halo"}, 540, 960)
        self.assertFalse(narrow["overflows"])

    # ---- M6: v1.1.0 behaviour coverage --------------------------------------
    def test_r2_spawn_context_workers_render_frames(self):
        import multiprocessing as mp
        from concurrent.futures import ProcessPoolExecutor
        if sys.platform == "win32":
            self.skipTest("spawn pool under the unittest __main__ is exercised on macOS/Linux CI")
        sb = {
            "width": 540, "height": 960, "fps": 4, "palette": "desert-amber",
            "scenes": [{"id": "s1", "duration": 1.0, "layers": [{"type": "sky_gradient"}]}],
        }
        ctx = mp.get_context("spawn")
        with ProcessPoolExecutor(max_workers=1, mp_context=ctx,
                                 initializer=cli._init_worker,
                                 initargs=(sb, ".", 0.5, False, "pillow")) as pool:
            results = list(pool.map(cli._render_chunk_bytes, [[0, 1]]))
        self.assertEqual([idx for idx, _ in results[0]], [0, 1])
        local = engine.LayerCutRenderer(sb, proxy_scale=0.5)
        self.assertEqual(results[0][0][1], local.render_frame(0).tobytes())
        self.assertEqual(results[0][1][1], local.render_frame(1).tobytes())

    def test_r2_ffmpeg_pipe_cmd_audio_fit_modes(self):
        shortest = cli.build_ffmpeg_pipe_cmd(270, 480, 12, Path("o.mp4"), duration_s=2.0,
                                             audio_path=Path("a.wav"), audio_fit="shortest")
        self.assertIn("-shortest", shortest)
        self.assertNotIn("apad", " ".join(shortest))
        pad = cli.build_ffmpeg_pipe_cmd(270, 480, 12, Path("o.mp4"), duration_s=2.0,
                                        audio_path=Path("a.wav"), audio_fit="pad")
        self.assertIn("apad", " ".join(pad))

    def test_r2_ffmpeg_pipe_broken_pipe_and_stderr_drain(self):
        import io as _io

        class _BrokenStdin:
            def write(self, data):
                raise BrokenPipeError("ffmpeg closed stdin")
            def close(self):
                pass

        class _OkStdin:
            def __init__(self):
                self.buf = bytearray()
            def write(self, data):
                self.buf.extend(data)
                return len(data)
            def close(self):
                pass

        class _FakeProc:
            def __init__(self, stdin):
                self.stdin = stdin
                self.stderr = _io.BytesIO(b"ffmpeg log line")
            def wait(self):
                return 0

        broken = _FakeProc(_BrokenStdin())
        with mock.patch.object(cli.subprocess, "Popen", return_value=broken):
            ret, was_broken, err = cli._run_ffmpeg_pipe(["ffmpeg"], [b"f0", b"f1"])
        self.assertEqual(ret, 0)
        self.assertTrue(was_broken)
        self.assertIn("ffmpeg log line", err)

        ok = _FakeProc(_OkStdin())
        with mock.patch.object(cli.subprocess, "Popen", return_value=ok):
            ret, was_broken, err = cli._run_ffmpeg_pipe(["ffmpeg"], [b"f0", b"f1"])
        self.assertEqual(ret, 0)
        self.assertFalse(was_broken)
        self.assertEqual(bytes(ok.stdin.buf), b"f0f1")
        self.assertIn("ffmpeg log line", err)

    def test_r2_rasterize_svg_via_cairosvg_and_resvg_binary(self):
        import io as _io
        import os as _os
        import types as _types
        buf = _io.BytesIO()
        Image.new("RGB", (8, 6), (10, 20, 30)).save(buf, format="PNG")
        fake_cairo = _types.SimpleNamespace(
            svg2png=lambda bytestring, output_width, output_height: buf.getvalue())
        with mock.patch.object(cli, "_get_cairosvg", return_value=fake_cairo):
            img = cli.rasterize_svg_via_resvg("<svg/>", 8, 6)
        self.assertEqual(img.size, (8, 6))
        self.assertEqual(img.mode, "RGB")

        if _os.name == "nt":
            self.skipTest("fake resvg shell script requires a POSIX host")
        with tempfile.TemporaryDirectory() as td:
            script = Path(td) / "resvg"
            script.write_text(
                f"#!{sys.executable}\n"
                "import sys\n"
                "from PIL import Image\n"
                "w = int(sys.argv[sys.argv.index('--width') + 1])\n"
                "h = int(sys.argv[sys.argv.index('--height') + 1])\n"
                "Image.new('RGB', (w, h), (1, 2, 3)).save(sys.argv[2])\n",
                encoding="utf-8")
            script.chmod(0o755)
            with mock.patch.object(cli, "_get_cairosvg", return_value=None), \
                    mock.patch.object(cli.shutil, "which", return_value=str(script)):
                img = cli.rasterize_svg_via_resvg("<svg/>", 10, 7)
            self.assertEqual(img.size, (10, 7))

    def test_r2_cli_mp4_audio_fit_shortest_end_to_end(self):
        import shutil as _shutil
        import wave as _wave
        if not _shutil.which("ffmpeg"):
            self.skipTest("ffmpeg not installed on host")
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            sb = {
                "width": 560, "height": 960, "fps": 6, "palette": "desert-amber",
                "scenes": [{"id": "s1", "duration": 1.5, "layers": [{"type": "sky_gradient"}]}],
            }
            sb_path = td_p / "sb.json"
            sb_path.write_text(json.dumps(sb), encoding="utf-8")
            wav_path = td_p / "short.wav"
            with _wave.open(str(wav_path), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(8000)
                wf.writeframes(b"\x00\x00" * 2400)  # 0.3s of silence
            out_mp4 = td_p / "out.mp4"
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "render_layercut.py"), str(sb_path),
                 "--proxy", "0.25", "--audio", str(wav_path), "--audio-fit", "shortest",
                 "--out", str(out_mp4)],
                capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr[-500:])
            self.assertTrue(out_mp4.exists())
            self.assertGreater(out_mp4.stat().st_size, 0)


class TestAuditRound3Fixes(unittest.TestCase):
    """Regression tests for the round-3 external audit findings (N1, N2)."""

    # ---- N1: haze mask must not rely on an SVG <filter> -------------------
    def test_r3_svg_haze_mask_uses_white_alpha_image_without_filter(self):
        import base64 as _b64
        import io as _io
        with tempfile.TemporaryDirectory() as td:
            plate = Path(td) / "plate.png"
            img = Image.new("RGBA", (80, 80), (10, 10, 10, 255))
            alpha = img.split()[3]
            alpha.paste(0, (40, 0, 80, 80))
            img.putalpha(alpha)
            img.save(plate)
            sb = {
                "width": 540, "height": 960, "fps": 12, "palette": "desert-amber",
                "scenes": [{"id": "s1", "duration": 2.0, "layers": [
                    {"type": "sky_gradient"},
                    {"type": "image_layer", "src": "plate.png", "x": 0.5, "y": 0.5, "w": 0.4, "haze": 0.4},
                ]}],
            }
            comp = svgcomp.LayerCutSVGCompiler(sb, storyboard_dir=Path(td))
            svg = comp.compile_frame_svg(6)
            ET.fromstring(svg)
            # No filter anywhere: CairoSVG ignores feColorMatrix, so the old
            # filter-normalised mask was renderer-dependent.
            self.assertNotIn("<filter", svg)
            self.assertNotIn("feColorMatrix", svg)
            self.assertIn("<mask", svg)
            self.assertIn('mask="url(#haze_mask_', svg)
            # The mask image must be the white-RGBA copy: decode every PNG
            # data URI in the mask and require one whose RGB is all white
            # and whose alpha reproduces the source (opaque left half,
            # transparent right half).
            mask_section = svg[svg.index("<mask"):svg.index("</mask>")]
            found = False
            for uri in mask_section.split('href="')[1:]:
                uri = uri.split('"', 1)[0]
                if not uri.startswith("data:image/png;base64,"):
                    continue
                mim = Image.open(_io.BytesIO(_b64.b64decode(uri.split(",", 1)[1]))).convert("RGBA")
                px = mim.load()
                if px[5, 40][:3] == (255, 255, 255) and px[5, 40][3] == 255 and px[75, 40][3] == 0:
                    found = True
            self.assertTrue(found, "mask does not contain a white-RGBA copy of the source alpha")

    def test_r3_svg_haze_mask_also_used_for_actor_sprites(self):
        with tempfile.TemporaryDirectory() as td:
            plate = Path(td) / "plate.png"
            Image.new("RGBA", (40, 40), (30, 30, 30, 255)).save(plate)
            sb = {
                "width": 540, "height": 960, "fps": 12, "palette": "desert-amber",
                "scenes": [{"id": "s1", "duration": 2.0, "layers": [
                    {"type": "sky_gradient"},
                    {"type": "actor_layer", "src": "plate.png", "x": 0.4, "y": 0.8, "haze": 0.5},
                ]}],
            }
            comp = svgcomp.LayerCutSVGCompiler(sb, storyboard_dir=Path(td))
            svg = comp.compile_frame_svg(6)
            ET.fromstring(svg)
            self.assertNotIn("feColorMatrix", svg)
            self.assertIn('mask="url(#haze_mask_', svg)

    # ---- N2: render-time numeric fields must be type-validated -------------
    def test_r3_validator_rejects_non_numeric_render_fields(self):
        bad_layers = [
            {"type": "mountains", "seed": "x", "haze": "thick", "ridges": "many", "peaks": "lots"},
            {"type": "actor_layer", "scale": "big", "speed": "fast", "sprite_fps": "quick"},
            {"type": "sky_gradient", "mid_stop": "mid", "glow": "bright"},
            {"type": "ocean", "shimmer_x": "left", "count": "many", "speed": "slow"},
        ]
        sb = {"width": 540, "height": 960, "fps": 12,
              "scenes": [{"id": "s1", "duration": 2.0, "layers": bad_layers}]}
        report = validator.validate_dsl(sb)
        self.assertFalse(report["valid"])
        rules = [e["rule"] for e in report["errors"]]
        # 4 + 3 + 2 + 3 mistyped render fields across the layers above.
        self.assertEqual(rules.count("invalid-render-field-type"), 12)

    def test_r3_validator_rejects_non_numeric_root_seed_and_vignette(self):
        sb = {"width": 540, "height": 960, "fps": 12, "seed": "abc", "vignette": "dark",
              "scenes": [{"id": "s1", "duration": 2.0, "layers": [{"type": "sky_gradient"}]}]}
        report = validator.validate_dsl(sb)
        self.assertFalse(report["valid"])
        details = " ".join(e["detail"] for e in report["errors"] if e["rule"] == "invalid-root-field-type")
        self.assertIn("`seed`", details)
        self.assertIn("`vignette`", details)

    def test_r3_validator_rejects_bool_as_number_everywhere(self):
        sb = {"width": 540, "height": 960, "fps": True,
              "scenes": [{"id": "s1", "duration": True,
                          "camera": {"pan_x": [True, 0.0], "zoom": [1.0, True]},
                          "layers": [{"type": "sky_gradient"}]}]}
        report = validator.validate_dsl(sb)
        self.assertFalse(report["valid"])
        rules = [e["rule"] for e in report["errors"]]
        self.assertIn("invalid-root-field-type", rules)       # fps: true
        self.assertIn("invalid-duration-type", rules)         # duration: true
        self.assertEqual(rules.count("invalid-camera-range"), 2)  # pan_x + zoom bools

        sb2 = {"width": 540, "height": 960, "fps": 12,
               "scenes": [{"id": "s1", "duration": 2.0, "layers": [
                   {"type": "image_layer", "src": "nope.png", "x": True, "y": 0.5, "w": 0.4, "depth": True},
               ]}]}
        report2 = validator.validate_dsl(sb2)
        rules2 = [e["rule"] for e in report2["errors"]]
        self.assertIn("invalid-coordinate-type", rules2)      # x: true
        self.assertIn("invalid-depth-type", rules2)           # depth: true

    def test_r3_validator_accepts_numeric_render_fields(self):
        sb = {"width": 540, "height": 960, "fps": 12, "seed": 7, "vignette": 0.3,
              "scenes": [{"id": "s1", "duration": 2.0, "layers": [
                  {"type": "mountains", "seed": 3, "haze": 0.2, "ridges": 2, "peaks": 9},
                  {"type": "actor_layer", "scale": 1.0, "speed": 0.03, "sprite_fps": 6},
                  {"type": "particles", "count": 36, "speed": 1.0},
              ]}]}
        report = validator.validate_dsl(sb)
        self.assertTrue(report["valid"], report["errors"])


class TestAuditRound4Fixes(unittest.TestCase):
    """Regression tests for the round-4 external audit findings (v1.1.2)."""

    # ---- Item 1: degenerate canvas size must never crash the validator ---
    def test_r4_validator_survives_zero_and_false_dimensions(self):
        ui_layer = {"type": "title_card", "title": "Halo", "x": 0.5, "y": 0.4}
        for wv, hv in ((0, 1920), (False, 1920), (1080, 0), (1080, False)):
            sb = {"width": wv, "height": hv,
                  "scenes": [{"id": "s1", "duration": 3.0, "layers": [dict(ui_layer)]}]}
            # Before the fix this raised ZeroDivisionError inside
            # measure_ui_layer_layout (division by the ~zero canvas).
            report = validator.validate_dsl(sb)
            self.assertFalse(report["valid"])
            self.assertTrue(report["errors"])
            rules = [e["rule"] for e in report["errors"]]
            self.assertTrue(
                "invalid-dimensions" in rules or "invalid-root-field-type" in rules,
                f"width={wv!r} height={hv!r}: unexpected rules {rules}",
            )

    # ---- Item 2: explicit YAML null on numeric fields is an error --------
    def test_r4_validator_rejects_explicit_null_numeric_fields(self):
        sb = {"seed": None, "vignette": None,
              "scenes": [{"id": "s1", "duration": 3.0, "transition_duration": None,
                          "layers": [
                              {"type": "architecture", "variant": "skyline", "haze": None, "scale": None},
                              {"type": "title_card", "title": "Halo", "x": None, "y": 0.4, "start": None},
                          ]}]}
        report = validator.validate_dsl(sb)
        self.assertFalse(report["valid"])
        rules = [e["rule"] for e in report["errors"]]
        # Root seed + vignette (2), scene transition_duration (1).
        self.assertEqual(rules.count("invalid-root-field-type"), 2)
        self.assertEqual(rules.count("invalid-transition-duration-type"), 1)
        # Layer haze + scale.
        self.assertEqual(rules.count("invalid-render-field-type"), 2)
        # UI layer x: null and start: null.
        self.assertIn("invalid-coordinate-type", rules)
        self.assertIn("invalid-layer-timing-type", rules)

    # ---- Item 3: scale <= 0 rejected; skyline loops terminate anyway -----
    def test_r4_validator_rejects_nonpositive_scale(self):
        for bad_scale in (0, -1.5):
            sb = {"scenes": [{"id": "s1", "duration": 2.0, "layers": [
                {"type": "architecture", "variant": "skyline", "scale": bad_scale}]}]}
            report = validator.validate_dsl(sb)
            self.assertFalse(report["valid"])
            rules = [e["rule"] for e in report["errors"]]
            self.assertIn("invalid-render-field-range", rules)

    def test_r4_skyline_loops_terminate_with_zero_scale(self):
        # Defence in depth: even bypassing the validator, a zero scale must
        # not hang either engine (loop steps are floored).
        pal = engine.load_palettes()["nusantara-gold"]
        img = engine.render_architecture_plate(
            400, 300, 0, 0, 400, 300,
            {"type": "architecture", "variant": "skyline", "scale": 0}, pal, 42)
        self.assertEqual(img.size, (400, 300))

        sb = {"width": 540, "height": 960, "fps": 12, "palette": "desert-amber",
              "scenes": [{"id": "s1", "duration": 2.0, "layers": [
                  {"type": "sky_gradient"},
                  {"type": "architecture", "variant": "skyline", "scale": 0}]}]}
        svg = svgcomp.LayerCutSVGCompiler(sb).compile_frame_svg(0)
        ET.fromstring(svg)

    # ---- Item 4: numeric strings no longer pass coordinate checks --------
    def test_r4_validator_rejects_string_coordinates(self):
        sb = {"scenes": [{"id": "s1", "duration": 3.0, "layers": [
            {"type": "title_card", "title": "Halo", "x": "0.5", "y": 0.4, "w": "0.4", "depth": "1.0"}]}]}
        report = validator.validate_dsl(sb)
        self.assertFalse(report["valid"])
        rules = [e["rule"] for e in report["errors"]]
        self.assertIn("invalid-coordinate-type", rules)   # x: "0.5"
        self.assertIn("invalid-dimension-type", rules)    # w: "0.4"
        self.assertIn("invalid-depth-type", rules)        # depth: "1.0"

    # ---- Item 5: SVG procedural actor honours anchor "top-left" ----------
    def test_r4_svg_actor_top_left_anchor_offsets_silhouette(self):
        import re as _re

        def head_xy(anchor):
            sb = {"width": 540, "height": 960, "fps": 12, "palette": "desert-amber",
                  "scenes": [{"id": "s1", "duration": 2.0, "layers": [
                      {"type": "sky_gradient"},
                      {"type": "actor_layer", "x": 0.36, "y": 0.72, "anchor": anchor}]}]}
            svg = svgcomp.LayerCutSVGCompiler(sb).compile_frame_svg(0)
            m = _re.search(r'<circle cx="([\d.-]+)" cy="([\d.-]+)" r="6\.5"', svg)
            self.assertIsNotNone(m, "procedural actor head circle not found")
            return float(m.group(1)), float(m.group(2))

        cx_c, cy_c = head_xy("center")
        cx_t, cy_t = head_xy("top-left")
        # asc = 1.0 * min(540, 960) / 1080 = 0.5; the Pillow engine offsets
        # the ground point by (+24*asc, +134*asc) for anchor "top-left".
        self.assertAlmostEqual(cx_t - cx_c, 24 * 0.5)
        self.assertAlmostEqual(cy_t - cy_c, 134 * 0.5)

    # ---- Item 6: dump_yaml_stdlib keeps empty containers intact ----------
    def test_r4_dump_yaml_empty_containers_round_trip(self):
        data = {"scenes": [
            {"id": "s1", "layers": [{}]},
            {"id": "s2", "meta": {}, "tags": []},
            {"id": "s3", "layers": [], "extra": [{"a": {}}, {"b": []}]},
        ]}
        dumped = parser.dump_yaml_stdlib(data)
        self.assertNotIn('"{}"', dumped)
        self.assertNotIn('"[]"', dumped)
        self.assertEqual(parser.parse_yaml_stdlib(dumped), data)


class TestAuditRound5Fixes(unittest.TestCase):
    """Regression tests for the round-5 external audit findings (v1.1.3)."""

    # ---- Item 1: non-list `layers` is a validation error, not a warning --
    def test_r5_validator_rejects_non_list_layers(self):
        for bad in (None, "oops", 42, {"type": "sky_gradient"}):
            sb = {"width": 540, "height": 960,
                  "scenes": [{"id": "s1", "duration": 3.0, "layers": bad}]}
            report = validator.validate_dsl(sb)
            self.assertFalse(report["valid"], f"layers={bad!r} must be invalid")
            rules = [e["rule"] for e in report["errors"]]
            self.assertIn("invalid-layers-type", rules)
            warn_rules = [w["rule"] for w in report["warnings"]]
            self.assertNotIn("empty-scene", warn_rules)

    def test_r5_validator_still_warns_on_empty_or_missing_layers(self):
        for scene in ({"id": "s1", "duration": 3.0, "layers": []},
                      {"id": "s1", "duration": 3.0}):
            sb = {"width": 540, "height": 960, "scenes": [scene]}
            report = validator.validate_dsl(sb)
            self.assertTrue(report["valid"])
            self.assertEqual(report["errors"], [])
            warn_rules = [w["rule"] for w in report["warnings"]]
            self.assertIn("empty-scene", warn_rules)

    def test_r5_renderers_survive_null_layers(self):
        # Defence in depth: even bypassing the validator, a null `layers`
        # must render as an empty scene instead of raising TypeError.
        sb = {"width": 270, "height": 480, "fps": 12, "palette": "desert-amber",
              "scenes": [{"id": "s1", "duration": 1.0, "layers": None}]}
        img = engine.LayerCutRenderer(sb).render_frame(0)
        self.assertEqual(img.size, (270, 480))
        svg = svgcomp.LayerCutSVGCompiler(sb).compile_frame_svg(0)
        ET.fromstring(svg)

    # ---- Item 3: nested lists serialize as blocks and round-trip --------
    def test_r5_dump_yaml_nested_lists_round_trip(self):
        data = {
            "grid": [[1, 2], [3, 4]],
            "rows": [{"cells": [[5, 6], [7]]}],
            "deep": [[["a", "b"], []], [[True, None]]],
            "mixed": [1, [2, 3], {"k": [[4]]}],
        }
        dumped = parser.dump_yaml_stdlib(data)
        self.assertNotIn('"[1, 2]"', dumped)
        self.assertNotIn('"[5, 6]"', dumped)
        self.assertEqual(parser.parse_yaml_stdlib(dumped), data)


if __name__ == "__main__":
    unittest.main()
