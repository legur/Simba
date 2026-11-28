"""Build the reusable Simba Motion offer card as an ASS overlay.

The builder is intentionally offline.  It substitutes approved offer fields,
optionally carries existing CaptionMotion events, and does not render media.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
import re
import unicodedata
from pathlib import Path
from typing import Any


FRAME_WIDTH = 1080
FRAME_HEIGHT = 1920
CARD_TEXT_STYLE = (
    "Style: CardText,Arial,52,&H00FFFFFF,&H000000FF,&H002B1B07,&H55000000,"
    "-1,0,0,0,100,100,0,0,1,0,1,7,0,0,0,1"
)
CARD_SHAPE_STYLE = (
    "Style: CardShape,Arial,12,&H002B1B07,&H000000FF,&H0047D7FF,&H99000000,"
    "0,0,0,0,100,100,0,0,1,1,4,7,0,0,0,1"
)
EVENT_FORMAT = "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"
TOP_LEVEL_FIELDS = {
    "schema_version",
    "start",
    "offer_duration",
    "conditions_duration",
    "direction",
    "dates",
    "ship",
    "price",
    "conditions",
    "transition",
}
REQUIRED_TOP_LEVEL_FIELDS = TOP_LEVEL_FIELDS - {"transition"}


def _number(value: Any, name: str, *, minimum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number")
    result = float(value)
    if not math.isfinite(result) or result < minimum:
        raise ValueError(f"{name} must be finite and at least {minimum}")
    return result


def _text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    if any(character in value for character in "{}\\\r\n"):
        raise ValueError(f"{name} contains unsafe ASS characters")
    if any(ord(character) < 32 for character in value):
        raise ValueError(f"{name} contains a control character")
    return value


def _object(value: Any, name: str, fields: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be an object")
    unknown = set(value) - fields
    missing = fields - set(value)
    if unknown or missing:
        raise ValueError(f"{name} fields differ: missing={sorted(missing)}, unknown={sorted(unknown)}")
    return value


def _validate(config: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(config, dict):
        raise ValueError("offer card config must be an object")
    unknown = set(config) - TOP_LEVEL_FIELDS
    missing = REQUIRED_TOP_LEVEL_FIELDS - set(config)
    if unknown or missing:
        raise ValueError(
            f"offer card fields differ: missing={sorted(missing)}, unknown={sorted(unknown)}"
        )
    version = config["schema_version"]
    if isinstance(version, bool) or version != 1:
        raise ValueError("schema_version must be 1")

    transition = config.get("transition", "standard")
    if not isinstance(transition, str) or transition not in {"standard", "linked"}:
        raise ValueError("transition must be 'standard' or 'linked'")
    price = _object(config["price"], "price", {"amount", "unit"})
    conditions = _object(config["conditions"], "conditions", {"title", "lines"})
    raw_lines = conditions["lines"]
    if not isinstance(raw_lines, list) or not 1 <= len(raw_lines) <= 4:
        raise ValueError("conditions.lines must contain from 1 to 4 strings")

    return {
        "schema_version": 1,
        "start": _number(config["start"], "start", minimum=0),
        "offer_duration": _number(
            config["offer_duration"],
            "offer_duration",
            minimum=4.8 if transition == "linked" else 4.2,
        ),
        "conditions_duration": _number(
            config["conditions_duration"], "conditions_duration", minimum=4.2
        ),
        "direction": _text(config["direction"], "direction"),
        "dates": _text(config["dates"], "dates"),
        "ship": _text(config["ship"], "ship"),
        "price": {
            "amount": _text(price["amount"], "price.amount"),
            "unit": _text(price["unit"], "price.unit"),
        },
        "conditions": {
            "title": _text(conditions["title"], "conditions.title"),
            "lines": [
                _text(item, f"conditions.lines[{index}]")
                for index, item in enumerate(raw_lines)
            ],
        },
        "transition": transition,
    }


def _ass_time(value: float) -> str:
    centiseconds = max(0, round(value * 100))
    return (
        f"{centiseconds // 360000}:"
        f"{centiseconds // 6000 % 60:02}:"
        f"{centiseconds // 100 % 60:02}."
        f"{centiseconds % 100:02}"
    )


def _rounded_box(width: int, height: int, radius: int = 28) -> str:
    return (
        f"m {radius} 0 l {width-radius} 0 b {width} 0 {width} 0 {width} {radius} "
        f"l {width} {height-radius} b {width} {height} {width} {height} {width-radius} {height} "
        f"l {radius} {height} b 0 {height} 0 {height} 0 {height-radius} "
        f"l 0 {radius} b 0 0 0 0 {radius} 0"
    )


def _event(layer: int, start: float, end: float, style: str, tags: str, text: str) -> str:
    if end <= start:
        raise ValueError(f"card event has no duration: {start}..{end}")
    return (
        f"Dialogue: {layer},{_ass_time(start)},{_ass_time(end)},"
        f"{style},,0,0,0,,{{{tags}}}{text}"
    )


def _estimated_width(text: str, font_size: int) -> float:
    units = 0.0
    for character in text:
        if character.isspace():
            units += 0.28
        elif character in 'WMШЩЮЖФМшщюжф' or unicodedata.east_asian_width(character) in {'W', 'F'}:
            units += 1.0
        elif character == '—':
            units += 1.0
        elif character in ".,;:!|'`-–()[]":
            units += 0.32
        elif character.isupper():
            units += 0.62
        elif character.isdigit():
            units += 0.56
        else:
            units += 0.52
    return units * font_size


def _fit_size(text: str, preferred: int, minimum: int, *, width: int = 808) -> int:
    for size in range(preferred, minimum - 1, -1):
        if _estimated_width(text, size) <= width:
            return size
    raise ValueError(f"text is too long to fit card width without truncation: {text!r}")


def _base_header() -> str:
    return (
        "[Script Info]\n"
        "Title: Simba Motion offer card\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {FRAME_WIDTH}\n"
        f"PlayResY: {FRAME_HEIGHT}\n"
        "WrapStyle: 0\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
        "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding"
    )


def _caption_time(value: str) -> int:
    match = re.fullmatch(r'([0-9]+):([0-5][0-9]):([0-5][0-9])\.([0-9]{2})', value)
    if match is None:
        raise ValueError(f'invalid CaptionMotion timestamp: {value!r}')
    hours, minutes, seconds, centiseconds = map(int, match.groups())
    return ((hours * 60 + minutes) * 60 + seconds) * 100 + centiseconds


def _caption_source(captions_ass: str | None) -> tuple[str, list[str]]:
    if captions_ass is None:
        return _base_header(), []
    if "[Events]" not in captions_ass or "[V4+ Styles]" not in captions_ass:
        raise ValueError("captions ASS must contain styles and events")
    for name, expected in (("PlayResX", FRAME_WIDTH), ("PlayResY", FRAME_HEIGHT)):
        match = re.search(rf"(?mi)^{name}:\s*(\d+)\s*$", captions_ass)
        if match is None or int(match.group(1)) != expected:
            raise ValueError(f"captions ASS {name} must be {expected}")

    header, events = captions_ass.split("[Events]", 1)
    header_lines = [
        line
        for line in header.rstrip().splitlines()
        if not re.match(r"(?i)^Style:\s*(?:CardText|CardShape)\s*,", line)
    ]
    captions: list[str] = []
    for line in events.splitlines():
        if not line.startswith("Dialogue:"):
            continue
        row = line.split(",", 9)
        if len(row) != 10 or row[3] != "CaptionMotion":
            continue
        if _caption_time(row[2]) <= _caption_time(row[1]):
            raise ValueError('CaptionMotion event end must be after start')
        try:
            layer = int(row[0].split(":", 1)[1].strip())
        except ValueError as error:
            raise ValueError("CaptionMotion event has an invalid layer") from error
        if layer < 3:
            row[0] = "Dialogue: 3"
            line = ",".join(row)
        captions.append(line)
    if not captions:
        raise ValueError('captions ASS contains no CaptionMotion events; use the existing motion builder first')
    if not re.search(r'(?mi)^Style:\s*CaptionMotion\s*,', header):
        raise ValueError('captions ASS is missing the CaptionMotion style')
    return "\n".join(header_lines), captions


def build(config: dict[str, Any], captions_ass: str | None = None) -> tuple[str, dict[str, Any]]:
    """Return an ASS document and a machine-readable build receipt."""

    data = _validate(config)
    start = data["start"]
    phase = start + data["offer_duration"]
    end = phase + data["conditions_duration"]
    header, captions = _caption_source(captions_ass)
    linked = data["transition"] == "linked"
    transition_start = phase - 10 / 24
    expansion_start = phase - 9 / 24
    offer_text_end = phase - 7 / 24
    settled = phase + 19 / 24

    lines: list[str] = []
    panel_specs = (
        (
            start + 0.04,
            expansion_start if linked else phase,
            600,
            r"\an7\move(80,174,80,150,0,360)\fad(180,0)"
            if linked
            else r"\an7\move(80,174,80,150,0,360)\fad(180,150)",
        ),
        (
            settled if linked else phase,
            end,
            650,
            r"\an7\pos(80,150)\fad(0,150)"
            if linked
            else r"\an7\move(80,174,80,150,0,360)\fad(180,150)",
        ),
    )
    for panel_start, panel_end, height, entrance in panel_specs:
        panel_tags = (
            entrance
            +
            r"\1c&H2B1B07&\1a&H22&\3c&H47D7FF&\3a&H99&\bord1.2\shad5\p1"
        )
        lines.append(
            _event(0, panel_start, panel_end, "CardShape", panel_tags, _rounded_box(920, height))
        )
        accent_tags = (
            (r"\an7\pos(136,190)\fad(180,0)" if linked and height == 600
             else r"\an7\pos(136,190)\fad(180,150)")
            + r"\1c&H47D7FF&"
            r"\1a&H00&\bord0\shad0\p1"
        )
        accent_start = start + 0.18 if linked and height == 600 else panel_start + 0.14
        accent_end = transition_start if linked and height == 600 else panel_end
        lines.append(
            _event(1, accent_start, accent_end, "CardShape", accent_tags,
                   "m 0 0 l 88 0 88 6 0 6")
        )

    def add_text(
        event_start: float,
        event_end: float,
        value: str,
        y: int,
        preferred_size: int,
        minimum_size: int,
        colour: str = "FFFFFF",
        rise: int = 14,
    ) -> None:
        size = _fit_size(value, preferred_size, minimum_size)
        tags = (
            rf"\an7\move(136,{y+rise},136,{y},0,340)\fs{size}\c&H00{colour}&"
            r"\fad(200,160)\fscx96\fscy96\t(0,360,\fscx100\fscy100)"
        )
        lines.append(_event(2, event_start, event_end, "CardText", tags, value))

    first_block_end = offer_text_end if linked else phase
    add_text(start + 0.26, first_block_end, data["direction"], 224, 56, 36)
    add_text(start + 1.00, first_block_end, data["dates"], 320, 52, 32)
    add_text(start + 1.70, first_block_end, data["ship"], 400, 46, 32, "F0EAE2")
    add_text(start + 3.25, first_block_end, data["price"]["amount"], 478, 116, 60, "47D7FF", 20)
    add_text(start + 3.48, first_block_end, data["price"]["unit"], 628, 44, 32)

    conditions_base = settled if linked else phase
    add_text(
        conditions_base + (0.05 if linked else 0.18),
        end,
        data["conditions"]["title"],
        224,
        54,
        36,
    )
    line_specs = (
        (0.27 if linked else 0.48, 334, 44, 32, "FFFFFF"),
        (0.49 if linked else 0.70, 398, 44, 32, "FFFFFF"),
        (3.00, 532, 44, 32, "FFFFFF"),
        (3.25, 600, 54, 32, "47D7FF"),
    )
    for value, (delay, y, preferred, minimum, colour) in zip(
        data["conditions"]["lines"], line_specs, strict=False
    ):
        line_base = conditions_base if delay < 1 else phase
        add_text(line_base + delay, end, value, y, preferred, minimum, colour)
    if not linked and len(data["conditions"]["lines"]) >= 3:
        divider_tags = (
            r"\an7\pos(136,480)\fad(200,160)\1c&H47D7FF&"
            r"\1a&H66&\bord0\shad0\p1"
        )
        lines.append(
            _event(1, phase + 1.0, end, "CardShape", divider_tags,
                   "m 0 0 l 808 0 808 2 0 2")
        )

    transition_lines: list[str] = []
    if linked:
        transition_lines.extend(
            [
                _event(
                    0,
                    expansion_start,
                    phase,
                    "CardShape",
                    r"\an7\move(80,150,-24,-24,0,375)\1c&H2B1B07&\1a&H22&\3a&HFF&"
                    r"\bord0\shad0\fscx100\fscy100\t(0,375,\fscx122.608696\fscy328\1a&H00&)\p1",
                    _rounded_box(920, 600),
                ),
                _event(
                    0,
                    phase,
                    phase + 10 / 24 + 1e-9,
                    "CardShape",
                    r"\an7\pos(-24,-24)\1c&H2B1B07&\1a&H00&\bord0\shad0\p1",
                    _rounded_box(1128, 1968),
                ),
                _event(
                    0,
                    phase + 10 / 24 + 1e-9,
                    settled,
                    "CardShape",
                    r"\an7\move(-24,-24,80,150,0,375)\1c&H2B1B07&\1a&H00&"
                    r"\3c&H47D7FF&\3a&H99&\bord1.2\shad5\fscx122.608696\fscy302.769231"
                    r"\t(0,375,\fscx100\fscy100\1a&H22&)\p1",
                    _rounded_box(920, 650),
                ),
                _event(
                    1,
                    transition_start,
                    phase,
                    "CardShape",
                    r"\an7\move(136,190,136,480,0,417)\1c&H47D7FF&\1a&H00&"
                    r"\bord0\shad0\fscx100\fscy100\t(0,417,\fscx918.181818\fscy33.333333\1a&H66&)\p1",
                    "m 0 0 l 88 0 88 6 0 6",
                ),
                _event(
                    1,
                    phase,
                    end,
                    "CardShape",
                    r"\an7\pos(136,480)\fad(0,160)\1c&H47D7FF&\1a&H66&\bord0\shad0\p1",
                    "m 0 0 l 808 0 808 2 0 2",
                ),
            ]
        )

    output = (
        header.rstrip()
        + "\n"
        + CARD_TEXT_STYLE
        + "\n"
        + CARD_SHAPE_STYLE
        + "\n\n[Events]\n"
        + EVENT_FORMAT
        + "\n"
        + "\n".join(lines + captions + transition_lines)
        + "\n"
    )
    receipt = {
        "kind": "simba-motion-offer-card-build",
        "schema_version": 1,
        "fields": copy.deepcopy(
            {key: data[key] for key in ("direction", "dates", "ship", "price", "conditions")}
        ),
        "timeline": {
            "start": start,
            "offer_end": phase,
            "conditions_end": end,
            "offer_duration": data["offer_duration"],
            "conditions_duration": data["conditions_duration"],
        },
        "caption_events": len(captions),
        "transition": (
            {
                "mode": "linked",
                "start": transition_start,
                "settled": settled,
                "video_crossfade_seconds": 5 / 12,
            }
            if linked
            else {"mode": "standard"}
        ),
        "generation": {"paid_calls": 0, "network_calls": 0, "renders": 0},
    }
    return output, receipt


def _same_file(first: Path, second: Path) -> bool:
    if first.resolve() == second.resolve():
        return True
    try:
        return first.exists() and second.exists() and os.path.samefile(first, second)
    except OSError:
        return False


def _validate_output_paths(
    input_json: Path,
    output_ass: Path,
    captions_ass: Path | None,
    receipt: Path | None,
) -> None:
    inputs = [input_json] + ([captions_ass] if captions_ass is not None else [])
    for source in inputs:
        if _same_file(output_ass, source):
            raise ValueError(f"output_ass must not overwrite input {source}")
        if receipt is not None and _same_file(receipt, source):
            raise ValueError(f"receipt must not overwrite input {source}")
    if receipt is not None and _same_file(output_ass, receipt):
        raise ValueError("output_ass and receipt must be different paths")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input_json", type=Path)
    parser.add_argument("output_ass", type=Path)
    parser.add_argument("--captions-ass", type=Path)
    parser.add_argument("--receipt", type=Path)
    args = parser.parse_args()

    _validate_output_paths(args.input_json, args.output_ass, args.captions_ass, args.receipt)
    config = json.loads(args.input_json.read_text(encoding="utf-8-sig"))
    captions = (
        args.captions_ass.read_text(encoding="utf-8-sig")
        if args.captions_ass is not None
        else None
    )
    output, receipt = build(config, captions_ass=captions)

    args.output_ass.parent.mkdir(parents=True, exist_ok=True)
    args.output_ass.write_text(output, encoding="utf-8-sig")
    if args.receipt is not None:
        args.receipt.parent.mkdir(parents=True, exist_ok=True)
        args.receipt.write_text(
            json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    main()

