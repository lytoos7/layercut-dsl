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


if __name__ == "__main__":
    unittest.main()
