"""Plain-text outputs for people and downstream tools: screenplay, voice worklist, shot prompts."""

from __future__ import annotations

import csv
import json
import textwrap
from pathlib import Path

from .model import DEFAULT_STYLE, WORDS_PER_SECOND, Project

TIME_WORDS = {
    "DAY": "DAY", "GOLDEN_HOUR": "GOLDEN HOUR", "OVERCAST": "DAY", "NIGHT": "NIGHT",
    "INTERIOR_WARM": "EVENING", "INTERIOR_COOL": "NIGHT", "DRAMATIC": "DUSK",
}
LIGHT_TEXT = {
    "DAY": "bright sunny daylight, soft shadows",
    "GOLDEN_HOUR": "warm golden-hour sunlight, long soft shadows, glowing rim light",
    "OVERCAST": "soft diffused overcast light, gentle contrast",
    "NIGHT": "moonlit night, deep blues, warm practical lights",
    "INTERIOR_WARM": "cozy warm interior lamplight, amber glow",
    "INTERIOR_COOL": "cool blue interior light, crisp shadows",
    "DRAMATIC": "dramatic high-contrast light, strong rim light, rich saturated color",
}
NEGATIVE = ("photorealistic, live action, text, subtitles, watermark, logo, deformed hands, extra limbs, "
            "blurry, low quality, ugly, scary, gore")


def _out(proj: Project, *parts) -> Path:
    f = proj.p(*parts)
    f.parent.mkdir(parents=True, exist_ok=True)
    return f


def _style_look(proj: Project, bible: dict) -> str:
    look = (bible.get("style") or {}).get("look")
    if look:
        return look
    style = proj.meta.get("style")
    return style if isinstance(style, str) and style.strip() else DEFAULT_STYLE


def _names(bible: dict) -> dict:
    return {c["id"]: c for c in bible["characters"]}


def write_screenplay(proj: Project) -> Path:
    """out/screenplay.txt: sluglines, one action line per shot, character cues and dialogue."""
    bible = proj.bible
    chars = _names(bible)
    locs = {x["id"]: x for x in bible["locations"]}
    shots_by_scene: dict[str, list] = {}
    for s in proj.shots():
        shots_by_scene.setdefault(s["scene_id"], []).append(s)
    lines = [bible["title"].upper(), "", bible["logline"], ""]
    for seq in proj.sequences():
        lines += ["", f"=== SEQUENCE {seq['id']}: {seq['title']} ===", ""]
        if not proj.has("sequences", f"{seq['id']}.json"):
            continue
        for scene in proj.load("sequences", f"{seq['id']}.json")["scenes"]:
            loc = locs.get(scene["location_id"], {"name": scene["location_id"], "setting": "EXT"})
            tod = TIME_WORDS.get(scene.get("time_of_day", "DAY"), "DAY")
            lines += [f"{loc['setting']}. {loc['name'].upper()} - {tod}", ""]
            for shot in shots_by_scene.get(scene["id"], []):
                lines += textwrap.wrap(shot["action"], 72) + [""]
                for d in shot["dialogue"]:
                    name = chars.get(d["character"], {"name": d["character"]})["name"]
                    lines.append(" " * 20 + name.upper())
                    lines += [" " * 10 + w for w in textwrap.wrap(d["line"], 40)]
                    lines.append("")
    f = _out(proj, "out", "screenplay.txt")
    f.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return f


def _cell(value):
    """Spreadsheet-safe text: a cell starting with = + - @ (or tab/CR) would run as a formula, so mark it as text."""
    text = str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def write_voice_lines(proj: Project) -> Path:
    """out/voice_lines.csv: one row per dialogue line, the recording / TTS worklist."""
    chars = _names(proj.bible)
    f = _out(proj, "out", "voice_lines.csv")
    with f.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["shot_id", "scene_id", "character_id", "character_name", "voice", "line", "min_seconds"])
        for shot in proj.shots():
            for d in shot["dialogue"]:
                c = chars.get(d["character"], {"name": d["character"], "voice": ""})
                w.writerow([shot["id"], shot["scene_id"], _cell(d["character"]), _cell(c["name"]), _cell(c.get("voice", "")),
                            _cell(d["line"]), round(len(d["line"].split()) / WORDS_PER_SECOND, 2)])
    return f


def _words(text: str) -> str:
    return text.replace("_", " ").lower()


def write_shot_prompts(proj: Project) -> Path:
    """prompts/shots.jsonl: a self-contained text-to-video prompt per shot."""
    bible = proj.bible
    chars = _names(bible)
    locs = {x["id"]: x for x in bible["locations"]}
    look = _style_look(proj, bible)
    f = _out(proj, "prompts", "shots.jsonl")
    with f.open("w", encoding="utf-8") as fh:
        for s in proj.shots():
            loc = locs.get(s["location_id"])
            parts = [look.rstrip(".") + "."]
            if loc:
                parts.append(f"Location: {loc['name']} ({'interior' if loc['setting'] == 'INT' else 'exterior'}): {loc['description'].rstrip('.')}.")
            for cid in s["characters_in_frame"]:
                c = chars.get(cid)
                if c:
                    parts.append(f"{c['name']} is a {c['species']}: {c['look'].rstrip('.')}.")
            parts.append(f"Camera: {_words(s['size'])} shot, {_words(s['angle'])} angle, {s['lens_mm']:g}mm lens, "
                         f"{_words(s['movement'])} movement, shallow depth of field, motion blur.")
            parts.append(f"Lighting: {LIGHT_TEXT.get(s['lighting'], _words(s['lighting']))}.")
            parts.append(f"Action: {s['action'].rstrip('.')}.")
            if s.get("sfx"):
                parts.append(f"Sound: {s['sfx']}.")
            fh.write(json.dumps({
                "shot_id": s["id"], "duration_s": s["duration_s"], "prompt": " ".join(parts),
                "negative": NEGATIVE, "characters": s["characters_in_frame"], "dialogue": s["dialogue"],
            }, ensure_ascii=False) + "\n")
    return f
