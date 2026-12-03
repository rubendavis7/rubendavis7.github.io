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
import math
import os
import re
import unicodedata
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


class ProjectFileError(ValueError):
    """A project file is damaged (not JSON, or the wrong shape); the message names the file."""


class ValidationError(Exception):
    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__("; ".join(self.problems))


NARRATOR = "narrator"   # dialogue speaker that needs no bible entry


def slugify(text: str, fallback: str = "item") -> str:
    """Lowercase ascii slug; accents are folded ('Cafe Zurich'), other scripts are dropped."""
    folded = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9]+", "-", folded.lower()).strip("-")
    return s[:40].strip("-") or fallback


# Common ways a model spells the vocabulary; applied only when the plain spelling is not allowed.
ALIASES = {
    "CLOSE_UP": "CLOSE", "CLOSEUP": "CLOSE", "MEDIUM_CLOSE_UP": "MEDIUM_CLOSE", "EXTREME_CLOSE_UP": "EXTREME_CLOSE",
    "BIG_CLOSE_UP": "EXTREME_CLOSE", "MID": "MEDIUM", "MEDIUM_WIDE": "FULL", "LONG": "WIDE", "ESTABLISHING": "EXTREME_WIDE",
    "OTS": "OVER_SHOULDER", "OVER_THE_SHOULDER": "OVER_SHOULDER", "CUTAWAY": "INSERT",
    "EYE_LEVEL": "EYE", "LOW_ANGLE": "LOW", "HIGH_ANGLE": "HIGH", "BIRDS_EYE_VIEW": "BIRDS_EYE",
    "BIRD_S_EYE": "BIRDS_EYE", "BIRDSEYE": "BIRDS_EYE", "OVERHEAD": "BIRDS_EYE", "DUTCH_ANGLE": "DUTCH",
    "DOLLY_IN": "PUSH_IN", "PUSH": "PUSH_IN", "ZOOM_IN": "PUSH_IN", "DOLLY_OUT": "PULL_OUT", "PULL_BACK": "PULL_OUT",
    "ZOOM_OUT": "PULL_OUT", "PAN_L": "PAN_LEFT", "PAN_R": "PAN_RIGHT", "TRUCK_LEFT": "TRACK_LEFT",
    "TRUCK_RIGHT": "TRACK_RIGHT", "DOLLY_LEFT": "TRACK_LEFT", "DOLLY_RIGHT": "TRACK_RIGHT", "FIXED": "STATIC",
    "LOCKED": "STATIC", "NONE": "STATIC", "HAND_HELD": "HANDHELD", "ARC": "ORBIT", "CRANE": "CRANE_UP",
}


def _enum(value, allowed, default=None):
    """Normalize 'medium close' / 'Close-Up' / 'dolly in' to the vocabulary; None if unknown."""
    if value is None:
        return default
    v = re.sub(r"[^A-Za-z0-9]+", "_", str(value).strip().replace("'", "")).strip("_").upper()
    if v in allowed:
        return v
    for suffix in ("_SHOT", "_ANGLE", "_MOVE", "_MOVEMENT"):
        if v.endswith(suffix) and v[: -len(suffix)] in allowed:
            return v[: -len(suffix)]
    alias = ALIASES.get(v)
    return alias if alias in allowed else None


def _list(d, key, problems, where) -> list:
    """d[key] as a list: missing/null is empty, anything but a list is reported (never iterated)."""
    v = d.get(key)
    if v is None:
        return []
    if not isinstance(v, list):
        problems.append(f"{where}: '{key}' must be a list, not {type(v).__name__}")
        return []
    return v


def fps_of(*sources) -> float | int:
    """Frame rate from the first source dict that has a usable 'fps'; whole numbers stay int. Default 24."""
    for src in sources:
        try:
            fps = float((src or {}).get("fps") or 0)
        except (TypeError, ValueError):
            continue
        if math.isfinite(fps) and fps > 0:
            return int(fps) if fps == int(fps) else fps
    return 24


def _num(value, lo, hi, default):
    try:
        x = float(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, x)) if math.isfinite(x) else default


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
        "themes": [str(t) for t in _list(d, "themes", problems, "bible") if str(t).strip()],
    }
    st = d.get("style") if isinstance(d.get("style"), dict) else {}
    out["style"] = {
        "look": str(st.get("look") or DEFAULT_STYLE),
        "palette": [str(c) for c in _list(st, "palette", problems, "bible style")],
        "camera_language": str(st.get("camera_language") or ""),
    }
    chars, seen = [], set()
    for i, c in enumerate(_list(d, "characters", problems, "bible")):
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
    for i, loc in enumerate(_list(d, "locations", problems, "bible")):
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
        chars = [slugify(c) for c in _list(s, "character_ids", problems, where)]
        locs = [slugify(x) for x in _list(s, "location_ids", problems, where)]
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
        chars = [slugify(c) for c in _list(s, "character_ids", problems, where)]
        for c in chars:
            if c not in cids:
                problems.append(f"{where}: unknown character id '{c}' (use one of {sorted(cids)})")
        beats = [str(b) for b in _list(s, "beats", problems, where) if str(b).strip()]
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
        frame = [slugify(c) for c in _list(s, "characters_in_frame", problems, where)]
        for c in frame:
            if c not in cids:
                problems.append(f"{where}: unknown character id '{c}' (use one of {sorted(cids)})")
        dialogue = []
        for j, line in enumerate(_list(s, "dialogue", problems, where), 1):
            who = slugify((line or {}).get("character") or "") if isinstance(line, dict) else ""
            text = str(line.get("line") or "").strip() if isinstance(line, dict) else ""
            if who not in cids and who != NARRATOR:
                problems.append(f"{where}: dialogue {j} has unknown character '{who}' (use one of {sorted(cids)} or '{NARRATOR}')")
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
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except ValueError as e:         # includes JSONDecodeError and bad UTF-8
            raise ProjectFileError(f"{f} is damaged ({e}). Fix or delete it, then re-run `write` "
                                   "(add --force --only <id> to redo one scene).") from None

    def save(self, data, *parts) -> Path:
        f = self.p(*parts)
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(f.suffix + ".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, f)
        return f

    def has(self, *parts) -> bool:
        return self.p(*parts).is_file()

    def usable(self, *parts, key: str | None = None) -> bool:
        """True if the file exists, parses as a JSON object, and (if given) holds `key`.
        Resume logic uses this so an empty or truncated file is redone, not mistaken for finished work."""
        try:
            data = self.load(*parts)
        except (FileNotFoundError, ProjectFileError):
            return False
        return isinstance(data, dict) and (key is None or key in data)

    def _checked(self, *parts, key: str) -> dict:
        data = self.load(*parts)
        if not isinstance(data, dict) or not isinstance(data.get(key), list):
            raise ProjectFileError(f"{self.p(*parts)} has no '{key}' list. Fix or delete it, then re-run `write` "
                                   "(add --force --only <id> to redo one scene).")
        return data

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

    def scenes(self, skip_damaged=False) -> list[dict]:
        out = []
        for seq in self.sequences():
            rel = ("sequences", f"{seq['id']}.json")
            if not self.has(*rel):
                continue
            if skip_damaged and not self.usable(*rel, key="scenes"):
                continue
            out.extend(self._checked(*rel, key="scenes")["scenes"])
        return out

    def shots(self, skip_damaged=False) -> list[dict]:
        """Every shot in story order, each annotated with its scene's location/title.
        skip_damaged=True ignores unreadable scene files instead of raising (used by `status`)."""
        out = []
        for scene in self.scenes(skip_damaged):
            rel = ("scenes", f"{scene['id']}.json")
            if not self.has(*rel):
                continue
            if skip_damaged and not self.usable(*rel, key="shots"):
                continue
            for shot in self._checked(*rel, key="shots")["shots"]:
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
