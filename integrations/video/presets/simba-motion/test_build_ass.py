from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import build_ass


EVENT_FORMAT = (
    "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"
)


def progressive_events(scene_start: float, scene_end: float, text: str) -> list[str]:
    tokens = text.split()
    step = (scene_end - scene_start) / len(tokens)
    result: list[str] = []
    for index in range(len(tokens)):
        start = scene_start + index * step
        end = scene_end if index == len(tokens) - 1 else scene_start + (index + 1) * step
        result.append(
            "Dialogue: 1,"
            f"{build_ass.ass_time(start)},{build_ass.ass_time(end)},Caption,,0,0,0,,"
            + " ".join(tokens[: index + 1])
        )
    return result


class SimbaMotionBuilderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.preset = Path(__file__).with_name("preset.json")

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def write_inputs(
        self,
        scene_texts: list[str],
        *,
        script_texts: list[str] | None = None,
        declared_duration: float | None = None,
    ) -> tuple[Path, Path, Path]:
        durations = [2.0] * len(scene_texts)
        total = sum(durations)
        cards = [
            r"Dialogue: 0,0:00:00.00,0:00:02.00,Card,,0,0,0,,{\an8\pos(540,150)}МАРШРУТ 2027\Nот 700",
            r"Dialogue: 0,0:00:02.00,0:00:04.00,Card,,0,0,0,,{\an2}Спокойный отдых",
        ]
        captions: list[str] = []
        cursor = 0.0
        for text, duration in zip(scene_texts, durations, strict=True):
            captions.extend(progressive_events(cursor, cursor + duration, text))
            cursor += duration
        source = (
            "[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\n\n"
            "[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
            "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
            "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
            "Alignment, MarginL, MarginR, MarginV, Encoding\n"
            "Style: Card,Arial,48,&H00FFFFFF,&H000000FF,&H00000000,&H00000000," 
            "-1,0,0,0,100,100,0,0,1,2,0,2,20,20,40,1\n\n"
            "[Events]\n"
            + EVENT_FORMAT
            + "\n"
            + "\n".join(cards + captions)
            + "\n"
        )
        source_path = self.root / "source.ass"
        script_path = self.root / "script.json"
        timing_path = self.root / "timing.json"
        source_path.write_text(source, encoding="utf-8")
        script_path.write_text(
            json.dumps(
                [
                    {"id": f"scene-{index + 1}", "text": text}
                    for index, text in enumerate(script_texts or scene_texts)
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        timing_path.write_text(
            json.dumps(
                {
                    "duration": total if declared_duration is None else declared_duration,
                    "scene_durations": durations,
                }
            ),
            encoding="utf-8",
        )
        return source_path, script_path, timing_path

    def replace_caption_times(
        self, source: Path, replacements: list[tuple[str, str]]
    ) -> None:
        lines = source.read_text(encoding="utf-8").splitlines()
        replacement_index = 0
        for index, line in enumerate(lines):
            if not line.startswith("Dialogue: 1,"):
                continue
            if replacement_index >= len(replacements):
                break
            parts = line.split(",", 9)
            parts[1], parts[2] = replacements[replacement_index]
            lines[index] = ",".join(parts)
            replacement_index += 1
        self.assertEqual(replacement_index, len(replacements))
        source.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def test_three_scenes_preserve_text_numbers_and_explicit_position(self) -> None:
        paths = self.write_inputs(
            ["Тихое море рядом.", "Выбираем удобный маршрут.", "Время отдыхать спокойно."]
        )

        output, receipt = build_ass.build(*paths, preset_path=self.preset)

        self.assertIn(r"\pos(540,150)", output)
        self.assertIn(r"МАРШРУТ 2027\Nот 700", output)
        positioned_line = next(line for line in output.splitlines() if "МАРШРУТ 2027" in line)
        self.assertIn(r"{\fad(220,240)}", positioned_line)
        self.assertNotIn(r"\fscx96", positioned_line)
        self.assertIn(r"\fscx96\fscy96\t(0,420,\fscx100\fscy100)", output)
        self.assertIn(r"\c&H0047D7FF&", output)
        self.assertEqual(receipt["script_validation"]["status"], "exact")
        self.assertEqual(len(receipt["script_validation"]["scenes"]), 3)
        self.assertTrue(receipt["card_validation"]["numeric_tokens_exact"])
        self.assertEqual(receipt["transition"]["overlap_frames"], 10)
        self.assertAlmostEqual(receipt["transition"]["actual_duration_seconds"], 5 / 12)

    def test_two_scenes_and_non_reference_fps_report_rounded_overlap(self) -> None:
        paths = self.write_inputs(["Лес встречает утром.", "Дорога ведёт домой."])
        preset_data = json.loads(self.preset.read_text(encoding="utf-8"))
        preset_data["transitions"]["output_fps"] = 30
        custom_preset = self.root / "preset-30fps.json"
        custom_preset.write_text(json.dumps(preset_data, ensure_ascii=False), encoding="utf-8")

        _, receipt = build_ass.build(*paths, preset_path=custom_preset)

        self.assertEqual(receipt["transition"]["overlap_frames"], 13)
        self.assertAlmostEqual(receipt["transition"]["requested_duration_seconds"], 5 / 12)
        self.assertAlmostEqual(receipt["transition"]["actual_duration_seconds"], 13 / 30)

    def test_mismatched_script_is_rejected(self) -> None:
        paths = self.write_inputs(
            ["Тихое море рядом.", "Выбираем удобный маршрут."],
            script_texts=["Тихое море рядом.", "Другой текст."],
        )

        with self.assertRaisesRegex(ValueError, "differ from script.json"):
            build_ass.build(*paths, preset_path=self.preset)

    def test_changed_preset_changes_generated_ass(self) -> None:
        paths = self.write_inputs(["Лес встречает утром.", "Дорога ведёт домой."])
        preset_data = json.loads(self.preset.read_text(encoding="utf-8"))
        preset_data["captions"]["font_size"] = 54
        preset_data["captions"]["y"] = 1500
        preset_data["captions"]["active_color_ass_bgr"] = "&H00112233&"
        custom_preset = self.root / "preset-custom.json"
        custom_preset.write_text(json.dumps(preset_data, ensure_ascii=False), encoding="utf-8")

        output, _ = build_ass.build(*paths, preset_path=custom_preset)

        self.assertIn("Style: CaptionMotion,Arial,54,", output)
        self.assertIn(r"\pos(540,1500)", output)
        self.assertIn(r"\c&H00112233&", output)
        self.assertNotIn(r"\c&H0047D7FF&", output)

    def test_invalid_timing_is_rejected(self) -> None:
        paths = self.write_inputs(
            ["Лес встречает утром.", "Дорога ведёт домой."], declared_duration=5.0
        )

        with self.assertRaisesRegex(ValueError, "scene durations sum"):
            build_ass.build(*paths, preset_path=self.preset)

    def test_non_finite_timing_is_rejected(self) -> None:
        paths = self.write_inputs(
            ["Лес встречает утром.", "Дорога ведёт домой."], declared_duration=float("nan")
        )

        with self.assertRaisesRegex(ValueError, "declared duration must be finite and positive"):
            build_ass.build(*paths, preset_path=self.preset)

    def test_source_resolution_must_match_preset(self) -> None:
        source, script, timing = self.write_inputs(
            ["Лес встречает утром.", "Дорога ведёт домой."]
        )
        source.write_text(
            source.read_text(encoding="utf-8").replace("PlayResX: 1080", "PlayResX: 720"),
            encoding="utf-8",
        )

        with self.assertRaisesRegex(ValueError, "resolution differs from preset frame"):
            build_ass.build(source, script, timing, preset_path=self.preset)

    def test_reversed_caption_cue_is_rejected(self) -> None:
        source, script, timing = self.write_inputs(["Один кадр."])
        self.replace_caption_times(source, [("0:00:01.00", "0:00:00.50")])

        with self.assertRaisesRegex(ValueError, "caption cue end must be after start"):
            build_ass.build(source, script, timing, preset_path=self.preset)

    def test_negative_caption_cue_is_rejected(self) -> None:
        source, script, timing = self.write_inputs(["Один кадр."])
        self.replace_caption_times(source, [("-1:59:59.00", "0:00:00.50")])

        with self.assertRaisesRegex(ValueError, "caption cue times must be finite and nonnegative"):
            build_ass.build(source, script, timing, preset_path=self.preset)

    def test_nonmonotonic_caption_starts_are_rejected(self) -> None:
        source, script, timing = self.write_inputs(["Первый второй."])
        self.replace_caption_times(
            source,
            [("0:00:00.50", "0:00:01.00"), ("0:00:00.25", "0:00:02.00")],
        )

        with self.assertRaisesRegex(ValueError, "caption cue starts must be nondecreasing"):
            build_ass.build(source, script, timing, preset_path=self.preset)

    def test_caption_cue_past_total_duration_is_rejected(self) -> None:
        source, script, timing = self.write_inputs(["Один кадр."])
        self.replace_caption_times(source, [("0:00:00.00", "0:00:02.02")])

        with self.assertRaisesRegex(ValueError, "caption cue exceeds total duration"):
            build_ass.build(source, script, timing, preset_path=self.preset)

    def test_centisecond_zero_length_caption_cue_is_rejected(self) -> None:
        source, script, timing = self.write_inputs(["Один кадр."])
        self.replace_caption_times(source, [("0:00:00.50", "0:00:00.50")])

        with self.assertRaisesRegex(ValueError, "caption cue end must be after start"):
            build_ass.build(source, script, timing, preset_path=self.preset)

    def test_tied_onset_tokens_remain_visible_in_positive_duration_group(self) -> None:
        source, script, timing = self.write_inputs(["Рима — рядом."])
        self.replace_caption_times(
            source,
            [("0:00:00.50", "0:00:00.75"), ("0:00:00.50", "0:00:01.00")],
        )

        output, receipt = build_ass.build(source, script, timing, preset_path=self.preset)

        visible_captions = [
            build_ass.strip_tags(line.split(",", 9)[9])
            for line in output.splitlines()
            if line.startswith("Dialogue: 1,")
        ]
        self.assertIn("Рима — рядом.", visible_captions)
        self.assertGreater(receipt["output_caption_events"], 0)

    def test_output_paths_cannot_overwrite_inputs_or_each_other(self) -> None:
        source, script, timing = self.write_inputs(
            ["Лес встречает утром.", "Дорога ведёт домой."]
        )
        output = self.root / "output.ass"

        for unsafe_output, unsafe_receipt, message in (
            (source, None, "output_ass must not overwrite input source_ass"),
            (output, script, "receipt must not overwrite input script_json"),
            (output, output, "output_ass and receipt must be different paths"),
        ):
            with self.subTest(message=message):
                with self.assertRaisesRegex(ValueError, message):
                    build_ass.validate_output_paths(
                        source,
                        script,
                        timing,
                        self.preset,
                        unsafe_output,
                        unsafe_receipt,
                    )


if __name__ == "__main__":
    unittest.main()
