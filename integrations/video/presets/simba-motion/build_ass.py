"""Build Simba Motion ASS from existing timed assets and a reusable preset.

The builder performs no generation, ASR, media download, or rendering. It
recovers word onsets from progressive caption events, validates every scene
against script.json, and preserves source cards exactly except for preset
animation tags.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any


DEFAULT_PRESET = Path(__file__).with_name("preset.json")


@dataclass(frozen=True)
class Word:
    text: str
    start: float
    scene: int


@dataclass(frozen=True)
class CaptionCue:
    start: float
    end: float
    text: str


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def ass_time(value: float) -> str:
    centiseconds = max(0, round(value * 100))
    hours, rem = divmod(centiseconds, 360_000)
    minutes, rem = divmod(rem, 6_000)
    seconds, cs = divmod(rem, 100)
    return f"{hours}:{minutes:02d}:{seconds:02d}.{cs:02d}"


def parse_time(raw: str) -> float:
    hours, minutes, rest = raw.split(":")
    seconds, centiseconds = rest.split(".")
    return int(hours) * 3600 + int(minutes) * 60 + int(seconds) + int(centiseconds) / 100


def strip_tags(text: str) -> str:
    return re.sub(r"\{[^}]*\}", "", text)


def load_preset(path: Path) -> dict[str, Any]:
    preset = json.loads(path.read_text(encoding="utf-8-sig"))
    for section in ("frame", "captions", "cards", "transitions"):
        if not isinstance(preset.get(section), dict):
            raise ValueError(f"preset section {section!r} is missing")
    captions = preset["captions"]
    cards = preset["cards"]
    transitions = preset["transitions"]
    positive_values = {
        "frame.width": preset["frame"].get("width"),
        "frame.height": preset["frame"].get("height"),
        "captions.font_size": captions.get("font_size"),
        "captions.max_words_per_group": captions.get("max_words_per_group"),
        "captions.max_characters_per_group": captions.get("max_characters_per_group"),
        "transitions.reference_fps": transitions.get("reference_fps"),
        "transitions.output_fps": transitions.get("output_fps"),
    }
    for label, value in positive_values.items():
        if (
            not isinstance(value, (int, float))
            or not math.isfinite(float(value))
            or value <= 0
        ):
            raise ValueError(f"preset {label} must be finite and positive")
    if captions.get("per_word_fade") is not False:
        raise ValueError("this builder supports the saved no-per-word-fade style only")
    if cards.get("explicitly_positioned_behavior") != "fade-only":
        raise ValueError("explicitly positioned cards must use fade-only behavior")
    duration = transitions.get("duration")
    if not isinstance(duration, dict):
        raise ValueError("transition duration must be a finite positive fraction")
    numerator = duration.get("numerator", 0)
    denominator = duration.get("denominator", 0)
    if (
        not isinstance(numerator, (int, float))
        or not isinstance(denominator, (int, float))
        or not math.isfinite(float(numerator))
        or not math.isfinite(float(denominator))
        or numerator <= 0
        or denominator <= 0
    ):
        raise ValueError("transition duration must be a finite positive fraction")
    return preset


def caption_style(preset: dict[str, Any]) -> str:
    captions = preset["captions"]
    return (
        f"Style: {captions['style_name']},{captions['font']},{captions['font_size']},"
        f"{captions['primary_color_ass_bgr']},{captions['secondary_color_ass_bgr']},"
        f"{captions['outline_color_ass_bgr']},{captions['back_color_ass_bgr']},"
        "-1,0,0,0,100,100,0,0,1,"
        f"{captions['outline']},{captions['shadow']},2,"
        f"{captions['margin_left']},{captions['margin_right']},"
        f"{captions['margin_vertical']},1"
    )


def transition_report(preset: dict[str, Any]) -> dict[str, Any]:
    transitions = preset["transitions"]
    duration = transitions["duration"]
    requested = float(duration["numerator"]) / float(duration["denominator"])
    fps = float(transitions["output_fps"])
    frames = math.floor(requested * fps + 0.5)
    return {
        "type": transitions["type"],
        "fps": transitions["output_fps"],
        "requested_duration_seconds": requested,
        "overlap_frames": frames,
        "actual_duration_seconds": frames / fps,
        "reference_fps": transitions["reference_fps"],
        "reference_overlap_frames": transitions["reference_overlap_frames"],
    }


def validate_output_paths(
    source_ass: Path,
    script_json: Path,
    timing_json: Path,
    preset: Path,
    output_ass: Path,
    receipt: Path | None,
) -> None:
    inputs = {
        path.resolve(): label
        for label, path in (
            ("source_ass", source_ass),
            ("script_json", script_json),
            ("timing_json", timing_json),
            ("preset", preset),
        )
    }
    output_resolved = output_ass.resolve()
    if output_resolved in inputs:
        raise ValueError(f"output_ass must not overwrite input {inputs[output_resolved]}")
    if receipt is None:
        return
    receipt_resolved = receipt.resolve()
    if receipt_resolved in inputs:
        raise ValueError(f"receipt must not overwrite input {inputs[receipt_resolved]}")
    if receipt_resolved == output_resolved:
        raise ValueError("output_ass and receipt must be different paths")


def parse_source(source: str) -> tuple[str, list[str], list[CaptionCue]]:
    if "[Events]" not in source:
        raise ValueError("source ASS has no [Events] section")
    header, events_block = source.split("[Events]", 1)
    layer_zero: list[str] = []
    captions: list[CaptionCue] = []
    for line in events_block.splitlines():
        if line.startswith("Dialogue: 0,"):
            layer_zero.append(line)
        elif line.startswith("Dialogue: 1,"):
            parts = line.split(",", 9)
            if len(parts) != 10:
                raise ValueError("malformed caption event")
            captions.append(
                CaptionCue(
                    start=parse_time(parts[1]),
                    end=parse_time(parts[2]),
                    text=strip_tags(parts[9]).strip(),
                )
            )
    if not layer_zero or not captions:
        raise ValueError("source ASS is missing cards or progressive captions")
    return header.rstrip(), layer_zero, captions


def validate_play_resolution(header: str, preset: dict[str, Any]) -> None:
    values: dict[str, int] = {}
    for key in ("PlayResX", "PlayResY"):
        match = re.search(rf"(?mi)^{key}:\s*(\d+)\s*$", header)
        if match is None:
            raise ValueError(f"source ASS is missing {key}")
        values[key] = int(match.group(1))
    expected_x = int(preset["frame"]["width"])
    expected_y = int(preset["frame"]["height"])
    if values["PlayResX"] != expected_x or values["PlayResY"] != expected_y:
        raise ValueError(
            "source ASS resolution differs from preset frame: "
            f"source={values['PlayResX']}x{values['PlayResY']}, preset={expected_x}x{expected_y}"
        )


def scene_boundaries(timing: dict[str, Any]) -> list[float]:
    raw_durations = timing.get("scene_durations")
    if not isinstance(raw_durations, list) or not raw_durations:
        raise ValueError("timing scene_durations must be a non-empty list")
    durations = [float(value) for value in raw_durations]
    if any(not math.isfinite(duration) or duration <= 0 for duration in durations):
        raise ValueError("scene durations must be finite and positive")
    boundaries = [0.0]
    for duration in durations:
        boundaries.append(boundaries[-1] + duration)
    declared = float(timing["duration"])
    if not math.isfinite(declared) or declared <= 0:
        raise ValueError("declared duration must be finite and positive")
    if abs(boundaries[-1] - declared) > 1e-6:
        raise ValueError(f"scene durations sum to {boundaries[-1]}, declared duration is {declared}")
    return boundaries


def validate_caption_cues(cues: list[CaptionCue], boundaries: list[float]) -> None:
    total_duration = boundaries[-1]
    rounding_tolerance = 0.011
    previous_start = -math.inf
    for index, cue in enumerate(cues, start=1):
        if (
            not math.isfinite(cue.start)
            or not math.isfinite(cue.end)
            or cue.start < 0
            or cue.end < 0
        ):
            raise ValueError(f"caption cue times must be finite and nonnegative (event {index})")
        if cue.end <= cue.start:
            raise ValueError(f"caption cue end must be after start (event {index})")
        if cue.start < previous_start:
            raise ValueError(f"caption cue starts must be nondecreasing (event {index})")
        if cue.end > total_duration + rounding_tolerance:
            raise ValueError(
                f"caption cue exceeds total duration (event {index}: {cue.end} > {total_duration})"
            )
        previous_start = cue.start


def scene_for_time(value: float, boundaries: list[float]) -> int:
    for index, end in enumerate(boundaries[1:]):
        if value < end - 0.005:
            return index
    return len(boundaries) - 2


def recover_word_onsets(
    cues: list[CaptionCue], boundaries: list[float]
) -> tuple[list[list[Word]], list[float]]:
    scene_words: list[list[Word]] = [[] for _ in boundaries[1:]]
    scene_ends = [boundaries[index + 1] for index in range(len(scene_words))]
    previous_by_scene: list[list[str]] = [[] for _ in scene_words]
    for cue in cues:
        scene = scene_for_time(cue.start, boundaries)
        current = cue.text.split()
        previous = previous_by_scene[scene]
        prefix = 0
        while prefix < len(previous) and prefix < len(current) and previous[prefix] == current[prefix]:
            prefix += 1
        if prefix != len(previous):
            prefix = 0
        for token in current[prefix:]:
            scene_words[scene].append(Word(token, cue.start, scene))
        previous_by_scene[scene] = current
        scene_ends[scene] = cue.end
    return scene_words, scene_ends


def validate_script(
    scene_words: list[list[Word]], script: list[dict[str, str]]
) -> list[dict[str, Any]]:
    if len(scene_words) != len(script):
        raise ValueError(f"scene count differs: ASS={len(scene_words)}, script={len(script)}")
    results: list[dict[str, Any]] = []
    for index, (words, item) in enumerate(zip(scene_words, script, strict=True), start=1):
        actual = " ".join(word.text for word in words)
        expected = item["text"]
        exact = actual == expected
        results.append(
            {
                "scene": index,
                "script_id": item["id"],
                "word_count": len(words),
                "exact": exact,
            }
        )
        if not exact:
            raise ValueError(
                f"scene {index} source captions differ from script.json\n"
                f"script={expected!r}\nsource={actual!r}"
            )
    return results


def sentence_chunks(words: list[Word]) -> list[list[Word]]:
    chunks: list[list[Word]] = []
    current: list[Word] = []
    for word in words:
        current.append(word)
        if re.search(r"[.!?](?:[»”']+)?$", word.text):
            chunks.append(current)
            current = []
    if current:
        chunks.append(current)
    return chunks


def partition_sentence(words: list[Word], max_words: int, max_chars: int) -> list[list[Word]]:
    """Partition a sentence into readable two-to-N-word phrases."""

    @lru_cache(maxsize=None)
    def solve(offset: int) -> tuple[tuple[int, int, int], tuple[int, ...]] | None:
        if offset == len(words):
            return (0, 0, 0), ()
        best: tuple[tuple[int, int, int], tuple[int, ...]] | None = None
        remaining = len(words) - offset
        sizes = tuple(range(max_words, 1, -1)) if remaining > 1 else (1,)
        for size in sizes:
            if size > remaining:
                continue
            phrase = " ".join(word.text for word in words[offset : offset + size])
            if len(phrase) > max_chars:
                continue
            tail = solve(offset + size)
            if tail is None:
                continue
            tail_score, tail_sizes = tail
            score = (
                tail_score[0] + 1,
                tail_score[1] + (max(2, max_words - 1) - size) ** 2,
                max(tail_score[2], len(phrase)),
            )
            candidate = score, (size,) + tail_sizes
            if best is None or candidate[0] < best[0]:
                best = candidate
        return best

    solution = solve(0)
    if solution is None:
        return [[word] for word in words]
    _, sizes = solution
    groups: list[list[Word]] = []
    cursor = 0
    for size in sizes:
        groups.append(words[cursor : cursor + size])
        cursor += size
    return groups


def build_groups(
    scene_words: list[list[Word]], max_words: int, max_chars: int
) -> list[list[list[Word]]]:
    result: list[list[list[Word]]] = []
    for words in scene_words:
        groups: list[list[Word]] = []
        for sentence in sentence_chunks(words):
            groups.extend(partition_sentence(sentence, max_words, max_chars))
        result.append(groups)
    return result


def active_line(group: list[Word], active: int, pop: bool, preset: dict[str, Any]) -> str:
    captions = preset["captions"]
    chunks: list[str] = []
    for index, word in enumerate(group):
        if index == active:
            scale = (
                captions["active_pop_percent"] if pop else captions["active_settle_percent"]
            )
            chunks.append(
                rf"{{\c{captions['active_color_ass_bgr']}\b1\fscx{scale}\fscy{scale}}}"
                f"{word.text}"
                rf"{{\r{captions['style_name']}}}"
            )
        else:
            chunks.append(word.text)
    return " ".join(chunks)


def caption_dialogues(
    groups_by_scene: list[list[list[Word]]],
    scene_caption_ends: list[float],
    preset: dict[str, Any],
) -> list[str]:
    captions = preset["captions"]
    pop_seconds = float(captions["active_pop_ms"]) / 1000
    x = int(preset["frame"]["width"]) // 2
    lines: list[str] = []
    for scene, groups in enumerate(groups_by_scene):
        for group_index, group in enumerate(groups):
            group_line_start = len(lines)
            for word_index, word in enumerate(group):
                if word_index + 1 < len(group):
                    end = group[word_index + 1].start
                elif group_index + 1 < len(groups):
                    end = groups[group_index + 1][0].start
                else:
                    end = scene_caption_ends[scene]
                if end <= word.start + 0.004:
                    continue
                pop_end = min(end, word.start + pop_seconds)
                tags = rf"{{\an2\pos({x},{captions['y']})}}"
                start_ass = ass_time(word.start)
                pop_end_ass = ass_time(pop_end)
                if start_ass == pop_end_ass:
                    continue
                lines.append(
                    f"Dialogue: 1,{start_ass},{pop_end_ass},"
                    f"{captions['style_name']},,0,0,0,,{tags}"
                    f"{active_line(group, word_index, True, preset)}"
                )
                if end - pop_end >= 0.015:
                    end_ass = ass_time(end)
                    if pop_end_ass == end_ass:
                        continue
                    lines.append(
                        f"Dialogue: 1,{pop_end_ass},{end_ass},"
                        f"{captions['style_name']},,0,0,0,,{tags}"
                        f"{active_line(group, word_index, False, preset)}"
                    )
            group_lines = lines[group_line_start:]
            group_text = " ".join(word.text for word in group)
            if not group_lines:
                raise ValueError(
                    f"caption group has no positive-duration output event: {group_text!r}"
                )
            if not any(strip_tags(line.split(",", 9)[9]) == group_text for line in group_lines):
                raise ValueError(f"caption group is not visible in output: {group_text!r}")
    return lines


def animate_card(line: str, preset: dict[str, Any]) -> str:
    cards = preset["cards"]
    parts = line.split(",", 9)
    if len(parts) != 10:
        raise ValueError("malformed card event")
    text = parts[9]
    fade = rf"\fad({cards['fade_in_ms']},{cards['fade_out_ms']})"
    if r"\pos(" in text or r"\move(" in text:
        entrance = "{" + fade + "}"
    else:
        entrance = (
            "{"
            + fade
            + rf"\fscx{cards['scale_from_percent']}\fscy{cards['scale_from_percent']}"
            + rf"\t(0,{cards['scale_duration_ms']},"
            + rf"\fscx{cards['scale_to_percent']}\fscy{cards['scale_to_percent']})"
            + "}"
        )
    parts[9] = entrance + text
    return ",".join(parts)


def validate_cards(source_lines: list[str], output_lines: list[str]) -> dict[str, Any]:
    if len(source_lines) != len(output_lines):
        raise ValueError("non-caption event count changed")
    for source, output in zip(source_lines, output_lines, strict=True):
        source_parts = source.split(",", 9)
        output_parts = output.split(",", 9)
        if source_parts[:9] != output_parts[:9]:
            raise ValueError("a source card's event fields changed")
        if strip_tags(source_parts[9]) != strip_tags(output_parts[9]):
            raise ValueError("a source card's visible text or line breaks changed")
        source_positions = re.findall(r"\\(?:pos|move)\([^}]+\)", source_parts[9])
        output_positions = re.findall(r"\\(?:pos|move)\([^}]+\)", output_parts[9])
        if source_positions != output_positions:
            raise ValueError("a source card's explicit position changed")
    source_visible = "\n".join(strip_tags(line.split(",", 9)[9]) for line in source_lines)
    output_visible = "\n".join(strip_tags(line.split(",", 9)[9]) for line in output_lines)
    source_numbers = re.findall(r"\d+(?:[-.,]\d+)*", source_visible)
    output_numbers = re.findall(r"\d+(?:[-.,]\d+)*", output_visible)
    if source_numbers != output_numbers:
        raise ValueError("numeric content changed")
    return {
        "event_count": len(source_lines),
        "visible_text_and_linebreaks_exact": True,
        "event_fields_exact": True,
        "explicit_pos_move_tags_exact": True,
        "numeric_tokens_exact": True,
    }


def build(
    source_path: Path,
    script_path: Path,
    timing_path: Path,
    preset_path: Path = DEFAULT_PRESET,
) -> tuple[str, dict[str, Any]]:
    preset = load_preset(preset_path)
    source = source_path.read_text(encoding="utf-8-sig")
    script = json.loads(script_path.read_text(encoding="utf-8-sig"))
    timing = json.loads(timing_path.read_text(encoding="utf-8-sig"))
    header, cards, cues = parse_source(source)
    validate_play_resolution(header, preset)
    boundaries = scene_boundaries(timing)
    validate_caption_cues(cues, boundaries)
    words, caption_ends = recover_word_onsets(cues, boundaries)
    script_results = validate_script(words, script)
    captions_config = preset["captions"]
    max_words = int(captions_config["max_words_per_group"])
    max_chars = int(captions_config["max_characters_per_group"])
    groups = build_groups(words, max_words, max_chars)
    flat_groups = [group for scene_groups in groups for group in scene_groups]
    if not flat_groups:
        raise ValueError("no caption groups recovered")
    if any(len(group) > max_words for group in flat_groups):
        raise ValueError("caption group exceeds maximum word count")
    if any(len(" ".join(word.text for word in group)) > max_chars for group in flat_groups):
        raise ValueError("caption group exceeds readability character limit")
    animated_cards = [animate_card(line, preset) for line in cards]
    card_validation = validate_cards(cards, animated_cards)
    captions = caption_dialogues(groups, caption_ends, preset)
    if not captions:
        raise ValueError("no positive-duration caption events generated")
    output = (
        header
        + "\n"
        + caption_style(preset)
        + "\n\n[Events]\n"
        + "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        + "\n".join(animated_cards + captions)
        + "\n"
    )
    receipt: dict[str, Any] = {
        "kind": "simba-motion-caption-build",
        "preset": {
            "id": preset["id"],
            "name": preset["name"],
            "version": preset["version"],
        },
        "duration_seconds": float(timing["duration"]),
        "scene_boundaries_seconds": boundaries,
        "script_validation": {"status": "exact", "scenes": script_results},
        "card_validation": card_validation,
        "caption_source_events": len(cues),
        "recovered_words": sum(len(scene) for scene in words),
        "caption_groups": len(flat_groups),
        "output_caption_events": len(captions),
        "readability": {
            "max_words_per_group": max_words,
            "max_characters_per_group": max_chars,
            "actual_max_characters": max(
                len(" ".join(word.text for word in group)) for group in flat_groups
            ),
            "longest_group": max(
                (" ".join(word.text for word in group) for group in flat_groups), key=len
            ),
        },
        "animation": {
            "active_colour_hex": captions_config["active_color_hex"],
            "active_colour_ass_bgr": captions_config["active_color_ass_bgr"],
            "active_pop_percent": captions_config["active_pop_percent"],
            "active_settle_percent": captions_config["active_settle_percent"],
            "active_pop_ms": captions_config["active_pop_ms"],
            "per_word_fades": captions_config["per_word_fade"],
            "cards": preset["cards"],
        },
        "transition": transition_report(preset),
        "generation": {"paid_calls": 0, "asr_calls": 0, "renders": 0},
    }
    return output, receipt


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("source_ass", type=Path)
    parser.add_argument("script_json", type=Path)
    parser.add_argument("timing_json", type=Path)
    parser.add_argument("output_ass", type=Path)
    parser.add_argument("--preset", type=Path, default=DEFAULT_PRESET)
    parser.add_argument("--receipt", type=Path)
    args = parser.parse_args()
    validate_output_paths(
        args.source_ass,
        args.script_json,
        args.timing_json,
        args.preset,
        args.output_ass,
        args.receipt,
    )
    output, receipt = build(
        args.source_ass, args.script_json, args.timing_json, preset_path=args.preset
    )
    args.output_ass.parent.mkdir(parents=True, exist_ok=True)
    args.output_ass.write_text(output, encoding="utf-8-sig")
    receipt["paths"] = {
        "source_ass": str(args.source_ass),
        "script_json": str(args.script_json),
        "timing_json": str(args.timing_json),
        "preset": str(args.preset),
        "output_ass": str(args.output_ass),
    }
    receipt["sha256"] = {
        "source_ass": sha256(args.source_ass),
        "script_json": sha256(args.script_json),
        "timing_json": sha256(args.timing_json),
        "preset": sha256(args.preset),
        "builder": sha256(Path(__file__)),
        "output_ass": sha256(args.output_ass),
    }
    if args.receipt:
        args.receipt.parent.mkdir(parents=True, exist_ok=True)
        args.receipt.write_text(
            json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    main()
