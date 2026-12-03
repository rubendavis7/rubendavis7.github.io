"""The writers' room: builds the movie top-down, one small model call at a time.

bible -> outline -> sequences (scene lists) -> scenes (shot lists)

Each call sees the bible plus a rolling recap of the last few scenes, so a 90-minute movie
stays consistent without ever putting the whole script into one prompt.  Every stage is
validated (and sent back to the model with the problems if invalid) and saved to disk, so a
failed run resumes exactly where it stopped."""

from __future__ import annotations

from . import prompts
from .llm import BadReply, LLMError
from .model import (Project, ValidationError, check_bible, check_outline, check_scene_list,
                    check_shot_list)

STAGES = ["bible", "outline", "sequences", "shots"]
MINUTES_PER_SEQUENCE = 6
RECAP_WINDOW = 6


def _ask(client, stage, prompt_fn, ctx, check, label, log, retries=2):
    """Ask, validate, and on a bad answer send the problems back to the model."""
    base = prompt_fn(ctx)
    prompt = base
    for attempt in range(retries + 1):
        try:
            return check(client.generate(stage, prompts.SYSTEM, prompt, ctx))
        except (ValidationError, BadReply) as e:
            problems = e.problems if isinstance(e, ValidationError) else [str(e)]
            if attempt == retries:
                raise LLMError(f"{label}: still invalid after {attempt + 1} tries: {'; '.join(problems)}") from e
            log(f"  {label}: fixing {len(problems)} problem(s), retrying")
            prompt = base + "\n\nYour last answer was rejected. Fix these and answer again:\n- " + "\n- ".join(problems)


def write_bible(proj: Project, client, log=print, force=False):
    if proj.has("bible.json") and not force:
        log("bible: exists, skipping")
        return
    m = proj.meta
    log("bible: writing")
    bible = _ask(client, "bible", prompts.bible_prompt,
                 {"idea": m["idea"], "minutes": m["minutes"], "audience": m["audience"],
                  "style": m.get("style"), "title": m.get("title")},
                 check_bible, "bible", log)
    proj.save(bible, "bible.json")
    m["title"] = bible["title"]
    proj.save(m, "project.json")


def write_outline(proj: Project, client, log=print, force=False):
    if proj.has("outline.json") and not force:
        log("outline: exists, skipping")
        return
    m, bible = proj.meta, proj.bible
    n = max(1, round(m["minutes"] / MINUTES_PER_SEQUENCE))
    log(f"outline: writing {n} sequences")
    ctx = {"bible": bible, "minutes": m["minutes"], "n_sequences": n}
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


def write_sequences(proj: Project, client, log=print, force=False, only=None):
    bible, outline = proj.bible, proj.outline
    for seq in outline["sequences"]:
        if only and seq["id"] != only:
            continue
        if proj.has("sequences", f"{seq['id']}.json") and not force:
            continue
        log(f"sequence {seq['id']}: planning scenes")
        ctx = {"bible": bible, "outline": outline, "sequence": seq, "previous": _recap(proj)}
        scenes = _ask(client, "scenes", prompts.scenes_prompt, ctx,
                      lambda d, s=seq: check_scene_list(d, bible, s), f"sequence {seq['id']}", log)
        proj.save(scenes, "sequences", f"{seq['id']}.json")


def write_shots(proj: Project, client, log=print, force=False, only=None):
    bible = proj.bible
    scenes = proj.scenes()
    if not scenes:
        raise FileNotFoundError("No scenes yet. Run the sequences stage first.")
    cont = proj.load("continuity.json", default={"scenes": []})
    for scene in scenes:
        if only and only not in (scene["id"], scene["sequence_id"]):
            continue
        if proj.has("scenes", f"{scene['id']}.json") and not force:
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
    stages = stages or STAGES
    if "bible" in stages:
        write_bible(proj, client, log, force)
    if "outline" in stages:
        write_outline(proj, client, log, force)
    if "sequences" in stages:
        write_sequences(proj, client, log, force, only)
    if "shots" in stages:
        write_shots(proj, client, log, force, only)
