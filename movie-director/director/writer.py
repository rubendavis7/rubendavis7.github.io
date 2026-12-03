"""The writers' room: builds the movie top-down, one small model call at a time.

bible -> outline -> sequences (scene lists) -> scenes (shot lists)

Each call sees the bible plus a rolling recap of the last few scenes, so a 90-minute movie
stays consistent without ever putting the whole script into one prompt.  Every stage is
validated (and sent back to the model with the problems if invalid) and saved to disk, so a
failed run resumes exactly where it stopped."""

from __future__ import annotations

import json
import math
import shutil
import time

from . import prompts
from .llm import BadReply, LLMError, Truncated
from .model import (Project, ValidationError, check_bible, check_outline, check_scene_list,
                    check_shot_list)

STAGES = ["bible", "outline", "sequences", "shots"]
MINUTES_PER_SEQUENCE = 6
RECAP_WINDOW = 6
MAX_SHOWN_REPLY = 6000      # characters of a rejected answer shown back to the model


def _rejected_text(reply) -> str:
    text = reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)
    return text if len(text) <= MAX_SHOWN_REPLY else text[:MAX_SHOWN_REPLY] + " ...[cut]"


def _ask(client, stage, prompt_fn, ctx, check, label, log, retries=2):
    """Ask, validate, and on a bad answer send back the rejected answer and its problems."""
    base = prompt_fn(ctx)
    prompt = base
    for attempt in range(retries + 1):
        reply = None
        try:
            reply = client.generate(stage, prompts.SYSTEM, prompt, ctx)
            return check(reply)
        except (ValidationError, BadReply, TypeError, AttributeError, KeyError, ValueError) as e:
            if isinstance(e, ValidationError):
                problems = e.problems
            elif isinstance(e, Truncated):
                problems = [f"{e}. Answer again with a much shorter reply: fewer and longer shots/scenes, "
                            "terse wording, no commentary."]
            elif isinstance(e, BadReply):
                problems = [str(e)]
            else:                                   # a reply shaped so oddly the validator tripped over it
                problems = [f"the JSON has an unexpected structure ({type(e).__name__}: {e}); "
                            "follow the requested shape exactly"]
            if isinstance(e, BadReply):
                reply = e.reply
            if attempt == retries:
                raise LLMError(f"{label}: still invalid after {attempt + 1} tries: {'; '.join(problems)}"
                               + (" (raise --max-tokens if replies keep being cut off)" if isinstance(e, Truncated) else "")) from e
            log(f"  {label}: fixing {len(problems)} problem(s), retrying")
            prompt = base
            if reply:
                prompt += "\n\nYOUR PREVIOUS ANSWER (rejected):\n" + _rejected_text(reply)
            prompt += "\n\nThat answer was rejected. Fix these and answer again with the complete JSON:\n- " + "\n- ".join(problems)


def _archive(proj: Project, names: list[str], why: str, log) -> None:
    """Move stale downstream work into previous/<timestamp>/ so nothing is lost but nothing stale is reused."""
    found = [n for n in names if proj.p(n).exists()]
    if not found:
        return
    dest = proj.p("previous", time.strftime("%Y%m%d-%H%M%S"))
    dest.mkdir(parents=True, exist_ok=True)
    for n in found:
        target = dest / n
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            shutil.rmtree(target) if target.is_dir() else target.unlink()
        shutil.move(str(proj.p(n)), str(target))
    log(f"  {why}: moved {', '.join(found)} to {dest.relative_to(proj.path)} (they no longer match)")


def _given_title(m: dict):
    """The title the user chose, or None. A title that is just the start of the idea is not a choice."""
    title = (m.get("title") or "").strip()
    idea = " ".join(str(m.get("idea") or "").split())
    return None if not title or idea.startswith(title) else title


def write_bible(proj: Project, client, log=print, force=False):
    if proj.usable("bible.json", key="characters") and not force:
        log("bible: exists, skipping")
        return
    m = proj.meta
    log("bible: writing")
    if force:
        _archive(proj, ["outline.json", "sequences", "scenes", "continuity.json"], "new bible", log)
    bible = _ask(client, "bible", prompts.bible_prompt,
                 {"idea": m["idea"], "minutes": m["minutes"], "audience": m["audience"],
                  "style": m.get("style"), "title": _given_title(m)},
                 check_bible, "bible", log)
    proj.save(bible, "bible.json")
    m["title"] = bible["title"]
    proj.save(m, "project.json")


def write_outline(proj: Project, client, log=print, force=False):
    if proj.usable("outline.json", key="sequences") and not force:
        log("outline: exists, skipping")
        return
    m, bible = proj.meta, proj.bible
    minutes = m.get("minutes")
    if not isinstance(minutes, (int, float)) or isinstance(minutes, bool) or not math.isfinite(minutes) or minutes <= 0:
        raise ValueError(f"project.json has minutes={minutes!r}; it must be a positive number")
    n = max(1, round(minutes / MINUTES_PER_SEQUENCE))
    log(f"outline: writing {n} sequences")
    if force:
        _archive(proj, ["sequences", "scenes", "continuity.json"], "new outline", log)
    ctx = {"bible": bible, "minutes": minutes, "n_sequences": n}
    outline = _ask(client, "outline", prompts.outline_prompt, ctx, lambda d: check_outline(d, bible), "outline", log)
    if len(outline["sequences"]) != n:
        log(f"  note: model wrote {len(outline['sequences'])} sequences (asked for {n}); keeping its structure")
    proj.save(outline, "outline.json")


def _recap(proj: Project, upto_scene_id: str | None = None) -> list[dict]:
    notes = proj.load("continuity.json", default={"scenes": []})["scenes"]
    if upto_scene_id:
        ids = [s["id"] for s in proj.scenes()]
        before = set(ids[: ids.index(upto_scene_id)]) if upto_scene_id in ids else set()
        notes = [n for n in notes if n["id"] in before]
    return notes[-RECAP_WINDOW:]


def _plan_recap(proj: Project, seq_id: str) -> list[dict]:
    """Story so far for scene planning: the scenes already planned for earlier sequences.
    A scene's written recap (continuity.json) is used when it exists, else its plan (purpose + beats)."""
    notes = {n["id"]: n["summary"] for n in proj.load("continuity.json", default={"scenes": []})["scenes"]}
    out = []
    for seq in proj.sequences():
        if seq["id"] == seq_id:
            break
        if not proj.usable("sequences", f"{seq['id']}.json", key="scenes"):
            continue
        for sc in proj.load("sequences", f"{seq['id']}.json")["scenes"]:
            out.append({"id": sc["id"], "title": sc["title"],
                        "summary": notes.get(sc["id"]) or " ".join([sc.get("purpose", "")] + sc.get("beats", [])).strip()})
    return out[-RECAP_WINDOW:]


def _unknown_only(only, kind, valid) -> ValueError:
    return ValueError(f"--only {only}: no such {kind}. Known ids start: {', '.join(list(valid)[:8])}"
                      + (" ..." if len(valid) > 8 else ""))


def write_sequences(proj: Project, client, log=print, force=False, only=None):
    bible, outline = proj.bible, proj.outline
    ids = [s["id"] for s in outline["sequences"]]
    if only and only not in ids:
        raise _unknown_only(only, "sequence", ids)
    for seq in outline["sequences"]:
        if only and seq["id"] != only:
            continue
        if proj.usable("sequences", f"{seq['id']}.json", key="scenes") and not force:
            continue
        log(f"sequence {seq['id']}: planning scenes")
        ctx = {"bible": bible, "outline": outline, "sequence": seq, "previous": _plan_recap(proj, seq["id"])}
        scenes = _ask(client, "scenes", prompts.scenes_prompt, ctx,
                      lambda d, s=seq: check_scene_list(d, bible, s), f"sequence {seq['id']}", log)
        old = proj.load("sequences", f"{seq['id']}.json")["scenes"] if proj.usable("sequences", f"{seq['id']}.json", key="scenes") else []
        if old:                                  # replanned: the old scenes' shot lists belong to the old plan
            _archive(proj, [f"scenes/{sc['id']}.json" for sc in old], f"replanned {seq['id']}", log)
            cont = proj.load("continuity.json", default={"scenes": []})
            gone = {sc["id"] for sc in old}
            cont["scenes"] = [n for n in cont["scenes"] if n["id"] not in gone]
            proj.save(cont, "continuity.json")
        proj.save(scenes, "sequences", f"{seq['id']}.json")


def write_shots(proj: Project, client, log=print, force=False, only=None):
    bible = proj.bible
    scenes = proj.scenes()
    if not scenes:
        raise FileNotFoundError("No scenes yet. Run the sequences stage first.")
    if only and only not in {x for sc in scenes for x in (sc["id"], sc["sequence_id"])}:
        raise _unknown_only(only, "scene or sequence", [sc["id"] for sc in scenes])
    cont = proj.load("continuity.json", default={"scenes": []})
    for scene in scenes:
        if only and only not in (scene["id"], scene["sequence_id"]):
            continue
        if proj.usable("scenes", f"{scene['id']}.json", key="shots") and not force:
            continue
        log(f"scene {scene['id']}: {scene['title']}")
        ctx = {"bible": bible, "scene": scene, "previous": _recap(proj, scene["id"])}
        result = _ask(client, "shots", prompts.shots_prompt, ctx,
                      lambda d, s=scene: check_shot_list(d, bible, s), f"scene {scene['id']}", log)
        total = sum(s["duration_s"] for s in result["shots"])
        want = scene["minutes"] * 60
        if want and abs(total - want) / want > 0.4:
            log(f"  note: shots run {total:.0f}s, scene was planned for {want:.0f}s")
        proj.save({"scene_id": scene["id"], "shots": result["shots"]}, "scenes", f"{scene['id']}.json")
        cont["scenes"] = [n for n in cont["scenes"] if n["id"] != scene["id"]]
        cont["scenes"].append({"id": scene["id"], "title": scene["title"], "summary": result["summary"]})
        order = {s["id"]: i for i, s in enumerate(scenes)}
        cont["scenes"].sort(key=lambda n: order.get(n["id"], 0))
        proj.save(cont, "continuity.json")


def write_all(proj: Project, client, stages=None, log=print, force=False, only=None):
    """Run the stages in order. With `only` (a sequence or scene id) the bible and outline are never
    redone, even with force: regenerating them would make every existing sequence and scene stale."""
    stages = stages or STAGES
    whole = force and not only
    if "bible" in stages:
        write_bible(proj, client, log, force=whole)
    if "outline" in stages:
        write_outline(proj, client, log, force=whole)
    if "sequences" in stages:
        seq_ids = [s["id"] for s in proj.sequences()]
        # a scene id given with the shots stage only targets the shots; replanning the sequence would orphan them
        if not only or only in seq_ids or "shots" not in stages:
            write_sequences(proj, client, log, force, only)
    if "shots" in stages:
        write_shots(proj, client, log, force, only)
