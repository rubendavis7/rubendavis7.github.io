"""Project layout, vocabulary and validation.

A project is a folder of plain JSON files, so every stage can be re-run, edited by hand
and resumed.  Long movies work because the story is built top-down in small pieces:

    bible.json            characters, locations, visual style
    outline.json          the movie as a list of sequences
    sequences/<sid>.json  each sequence as a list of scenes
    scenes/<scene>.json   each scene as a list of shots (the shot list)
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

SIZES = ["EXTREME_WIDE", "WIDE", "FULL", "MEDIUM", "MEDIUM_CLOSE", "CLOSE", "EXTREME_CLOSE", "OVER_SHOULDER", "INSERT"]
ANGLES = ["EYE", "LOW", "HIGH", "BIRDS_EYE", "DUTCH"]
MOVES = ["STATIC", "PUSH_IN", "PULL_OUT", "PAN_LEFT", "PAN_RIGHT", "TRACK_LEFT", "TRACK_RIGHT",
         "ORBIT", "CRANE_UP", "CRANE_DOWN", "HANDHELD"]
LIGHTING = ["DAY", "GOLDEN_HOUR", "OVERCAST", "NIGHT", "INTERIOR_WARM", "INTERIOR_COOL", "DRAMATIC"]

WORDS_PER_SECOND = 2.5  # comfortable cartoon dialogue pace
DEFAULT_STYLE = (
    "Stylized 3D feature animation: big expressive characters with exaggerated poses, saturated "
    "colors, soft cinematic lighting, shallow depth of field, fast comedic camera moves."
)


class ValidationError(Exception):
    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__("; ".join(self.problems))


def slugify(text: str, fallback: str = "item") -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")
    return s[:40] or fallback


def _enum(value, allowed, default=None):
    """Normalize 'medium close' / 'Medium-Close' to MEDIUM_CLOSE; return None if unknown."""
    if value is None:
        return default
    v = re.sub(r"[\s\-]+", "_", str(value).strip()).upper()
    return v if v in allowed else None


def _num(value, lo, hi, default):
    try:
        return max(lo, min(hi, float(value)))
    except (TypeError, ValueError):
        return default


def _text(d, key, problems, where, required=True):
    v = d.get(key)
    if isinstance(v, str) and v.strip():
        return v.strip()
    if required:
        problems.append(f"{where}: missing '{key}'")
    return ""


# ----------------------------------------------------------------------------- validators
# Each check_* returns a cleaned copy (enums normalized, numbers clamped) or raises
# ValidationError listing every problem, so the writer can send them back to the model.

def check_bible(d: dict) -> dict:
    problems: list[str] = []
    if not isinstance(d, dict):
        raise ValidationError(["bible must be a JSON object"])
    out = {
        "title": _text(d, "title", problems, "bible"),
        "logline": _text(d, "logline", problems, "bible"),
        "genre": _text(d, "genre", problems, "bible", required=False),
        "tone": _text(d, "tone", problems, "bible", required=False),
        "themes": [str(t) for t in d.get("themes", []) if str(t).strip()],
    }
    st = d.get("style") if isinstance(d.get("style"), dict) else {}
    out["style"] = {
        "look": str(st.get("look") or DEFAULT_STYLE),
        "palette": [str(c) for c in st.get("palette", [])],
        "camera_language": str(st.get("camera_language") or ""),
    }
    chars, seen = [], set()
    for i, c in enumerate(d.get("characters") or []):
        if not isinstance(c, dict):
            problems.append(f"characters[{i}] must be an object")
            continue
        name = _text(c, "name", problems, f"characters[{i}]")
        cid = slugify(c.get("id") or name, f"char{i}")
        if cid in seen:
            problems.append(f"duplicate character id '{cid}'")
        seen.add(cid)
        color = str(c.get("color") or "#c8a06e")
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            color = "#c8a06e"
        chars.append({
            "id": cid, "name": name,
            "species": str(c.get("species") or "character"),
            "role": str(c.get("role") or ""),
            "look": _text(c, "look", problems, f"character '{cid}'"),
            "personality": str(c.get("personality") or ""),
            "voice": str(c.get("voice") or ""),
            "arc": str(c.get("arc") or ""),
            "color": color,
            "height_m": _num(c.get("height_m"), 0.2, 8.0, 1.6),
        })
    if not chars:
        problems.append("bible needs at least one character")
    out["characters"] = chars
    locs, seenl = [], set()
    for i, loc in enumerate(d.get("locations") or []):
        if not isinstance(loc, dict):
            problems.append(f"locations[{i}] must be an object")
            continue
        name = _text(loc, "name", problems, f"locations[{i}]")
        lid = slugify(loc.get("id") or name, f"loc{i}")
        if lid in seenl:
            problems.append(f"duplicate location id '{lid}'")
        seenl.add(lid)
        setting = _enum(loc.get("setting"), ["INT", "EXT"], "EXT")
        locs.append({
            "id": lid, "name": name,
            "description": _text(loc, "description", problems, f"location '{lid}'"),
            "setting": setting,
            "ground_color": loc.get("ground_color") if re.fullmatch(r"#[0-9a-fA-F]{6}", str(loc.get("ground_color") or "")) else "#6fae4f",
        })
    if not locs:
        problems.append("bible needs at least one location")
    out["locations"] = locs
    if problems:
        raise ValidationError(problems)
    return out


def check_outline(d: dict, bible: dict) -> dict:
    problems: list[str] = []
    seqs = d.get("sequences") if isinstance(d, dict) else None
    if not isinstance(seqs, list) or not seqs:
        raise ValidationError(["outline needs a non-empty 'sequences' list"])
    cids = {c["id"] for c in bible["characters"]}
    lids = {x["id"] for x in bible["locations"]}
    out = []
    for i, s in enumerate(seqs, 1):
        where = f"sequence {i}"
        if not isinstance(s, dict):
            problems.append(f"{where} must be an object")
            continue
        chars = [slugify(c) for c in s.get("character_ids") or []]
        locs = [slugify(x) for x in s.get("location_ids") or []]
        for c in chars:
            if c not in cids:
                problems.append(f"{where}: unknown character id '{c}'")
        for x in locs:
            if x not in lids:
                problems.append(f"{where}: unknown location id '{x}'")
        out.append({
            "id": f"s{i:02d}",
            "act": int(_num(s.get("act"), 1, 5, 1)),
            "title": _text(s, "title", problems, where),
            "summary": _text(s, "summary", problems, where),
            "minutes": _num(s.get("minutes"), 0.5, 60, 5),
            "character_ids": chars, "location_ids": locs,
            "ends_with": str(s.get("ends_with") or ""),
        })
    if problems:
        raise ValidationError(problems)
    return {"sequences": out}


def check_scene_list(d: dict, bible: dict, seq: dict) -> dict:
    problems: list[str] = []
    scenes = d.get("scenes") if isinstance(d, dict) else None
    if not isinstance(scenes, list) or not scenes:
        raise ValidationError(["need a non-empty 'scenes' list"])
    cids = {c["id"] for c in bible["characters"]}
    lids = {x["id"] for x in bible["locations"]}
    out = []
    for i, s in enumerate(scenes, 1):
        where = f"scene {i}"
        if not isinstance(s, dict):
            problems.append(f"{where} must be an object")
            continue
        loc = slugify(s.get("location_id") or "")
        if loc not in lids:
            problems.append(f"{where}: unknown location_id '{loc}' (use one of {sorted(lids)})")
        chars = [slugify(c) for c in s.get("character_ids") or []]
        for c in chars:
            if c not in cids:
                problems.append(f"{where}: unknown character id '{c}' (use one of {sorted(cids)})")
        beats = [str(b) for b in s.get("beats") or [] if str(b).strip()]
        if not beats:
            problems.append(f"{where}: needs 'beats'")
        out.append({
            "id": f"{seq['id']}_c{i:02d}",
            "sequence_id": seq["id"],
            "title": _text(s, "title", problems, where),
            "location_id": loc,
            "time_of_day": _enum(s.get("lighting"), LIGHTING, "DAY") or "DAY",
            "character_ids": chars,
            "purpose": str(s.get("purpose") or ""),
            "beats": beats,
            "minutes": _num(s.get("minutes"), 0.1, 30, 1.0),
        })
    if problems:
        raise ValidationError(problems)
    return {"sequence_id": seq["id"], "scenes": out}


def check_shot_list(d: dict, bible: dict, scene: dict) -> dict:
    problems: list[str] = []
    shots = d.get("shots") if isinstance(d, dict) else None
    if not isinstance(shots, list) or not shots:
        raise ValidationError(["need a non-empty 'shots' list"])
    cids = {c["id"] for c in bible["characters"]}
    out = []
    for i, s in enumerate(shots, 1):
        where = f"shot {i}"
        if not isinstance(s, dict):
            problems.append(f"{where} must be an object")
            continue
        size = _enum(s.get("size"), SIZES)
        angle = _enum(s.get("angle"), ANGLES, "EYE")
        move = _enum(s.get("movement"), MOVES, "STATIC")
        light = _enum(s.get("lighting"), LIGHTING, scene.get("time_of_day", "DAY"))
        if size is None:
            problems.append(f"{where}: size must be one of {SIZES}")
        if angle is None:
            problems.append(f"{where}: angle must be one of {ANGLES}")
        if move is None:
            problems.append(f"{where}: movement must be one of {MOVES}")
        if light is None:
            problems.append(f"{where}: lighting must be one of {LIGHTING}")
        frame = [slugify(c) for c in s.get("characters_in_frame") or []]
        for c in frame:
            if c not in cids:
                problems.append(f"{where}: unknown character id '{c}' (use one of {sorted(cids)})")
        dialogue = []
        for j, line in enumerate(s.get("dialogue") or [], 1):
            who = slugify((line or {}).get("character") or "") if isinstance(line, dict) else ""
            text = str(line.get("line") or "").strip() if isinstance(line, dict) else ""
            if who not in cids:
                problems.append(f"{where}: dialogue {j} has unknown character '{who}'")
            if text:
                dialogue.append({"character": who, "line": text})
        duration = _num(s.get("duration_s"), 1.0, 20.0, 4.0)
        spoken = sum(len(x["line"].split()) for x in dialogue) / WORDS_PER_SECOND
        if spoken:
            duration = max(duration, round(spoken + 0.5, 1))  # never cut a line short
        out.append({
            "id": f"{scene['id']}_{i:03d}",
            "scene_id": scene["id"],
            "size": size, "angle": angle,
            "lens_mm": _num(s.get("lens_mm"), 14, 200, 35),
            "movement": move,
            "duration_s": round(duration, 1),
            "characters_in_frame": frame,
            "action": _text(s, "action", problems, where),
            "dialogue": dialogue,
            "lighting": light,
            "sfx": str(s.get("sfx") or ""),
            "music": str(s.get("music") or ""),
        })
    if problems:
        raise ValidationError(problems)
    return {"scene_id": scene["id"], "summary": str(d.get("summary") or "").strip(), "shots": out}


# ----------------------------------------------------------------------------- project
class Project:
    def __init__(self, path):
        self.path = Path(path)

    # --- locations on disk
    def p(self, *parts) -> Path:
        return self.path.joinpath(*parts)

    @property
    def exists(self) -> bool:
        return self.p("project.json").is_file()

    def load(self, *parts, default=None):
        f = self.p(*parts)
        if not f.is_file():
            if default is not None:
                return default
            raise FileNotFoundError(f"{f} not found. Run the earlier stages first (see `status`).")
        return json.loads(f.read_text(encoding="utf-8"))

    def save(self, data, *parts) -> Path:
        f = self.p(*parts)
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(f.suffix + ".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, f)
        return f

    def has(self, *parts) -> bool:
        return self.p(*parts).is_file()

    # --- typed access
    @property
    def meta(self) -> dict:
        return self.load("project.json")

    @property
    def bible(self) -> dict:
        return self.load("bible.json")

    @property
    def outline(self) -> dict:
        return self.load("outline.json")

    def sequences(self) -> list[dict]:
        return self.outline["sequences"]

    def scenes(self) -> list[dict]:
        out = []
        for seq in self.sequences():
            if self.has("sequences", f"{seq['id']}.json"):
                out.extend(self.load("sequences", f"{seq['id']}.json")["scenes"])
        return out

    def shots(self) -> list[dict]:
        """Every shot in story order, each annotated with its scene's location/title."""
        out = []
        for scene in self.scenes():
            if not self.has("scenes", f"{scene['id']}.json"):
                continue
            for shot in self.load("scenes", f"{scene['id']}.json")["shots"]:
                out.append({**shot, "scene_title": scene["title"], "location_id": scene["location_id"]})
        return out

    def character(self, cid: str) -> dict | None:
        return next((c for c in self.bible["characters"] if c["id"] == cid), None)

    def location(self, lid: str) -> dict | None:
        return next((x for x in self.bible["locations"] if x["id"] == lid), None)


def find_project(root: Path, name: str | None) -> Project:
    """Resolve a project by folder path, slug under root, or the only project present."""
    if name:
        direct = Path(name)
        if (direct / "project.json").is_file():
            return Project(direct)
        return Project(root / name)
    found = sorted(p.parent for p in root.glob("*/project.json"))
    if len(found) == 1:
        return Project(found[0])
    if not found:
        raise SystemExit(f"No projects in {root}. Start one with: director new \"your idea\"")
    raise SystemExit("More than one project; pick one with -p: " + ", ".join(p.name for p in found))
