"""Assemble per-shot renders and audio into the finished movie, and report project status.

Needs ffmpeg/ffprobe on PATH (and Pillow only when animatic cards are used as fallback).
Intermediate clips are Matroska with H.264 video and PCM audio so that concatenating
them cannot accumulate AAC padding drift; the final pass encodes AAC 48 kHz stereo.
"""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .model import Project, fps_of

VIDEO_EXTS = ("mp4", "mov")
AUDIO_EXTS = ("wav", "mp3", "m4a", "ogg", "flac")
MUSIC_LEVEL = 0.25
SAMPLE_RATE = 48000


# ----------------------------------------------------------------------------- helpers
def _settings(proj: Project) -> tuple[float, int, int]:
    """(fps, width, height) from project.json, with defaults; sizes forced even for yuv420p.
    fps keeps fractions (23.976) so frame counts agree with the Blender render scripts."""
    meta = proj.load("project.json", default={})
    style = meta.get("style") if isinstance(meta.get("style"), dict) else {}
    fps = fps_of(meta, style)
    res = meta.get("resolution") or style.get("resolution") or [1920, 1080]
    return fps, int(res[0]) // 2 * 2, int(res[1]) // 2 * 2


def _need(tool: str) -> str:
    path = shutil.which(tool)
    if not path:
        raise RuntimeError(f"{tool} not found on PATH; it is needed to assemble the movie")
    return path


def _run(cmd: list, cwd=None) -> None:
    r = subprocess.run([str(c) for c in cmd], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, cwd=cwd)
    if r.returncode:
        raise RuntimeError(f"{Path(str(cmd[0])).name} failed: {r.stderr[-1000:]}")


def _probe_duration(path) -> float:
    r = subprocess.run([_need("ffprobe"), "-v", "error", "-show_entries", "format=duration", "-of",
                        "default=nw=1:nk=1", str(path)], capture_output=True, text=True)
    return float(r.stdout.strip() or 0)


def _frame_count(duration_s: float, fps) -> int:
    return max(1, round(float(duration_s) * fps))


def _frames_present(d: Path) -> int:
    """How many frames f_0001, f_0002, ... exist in d without a gap (ffmpeg stops at the first gap)."""
    names = set(os.listdir(d))
    n = 0
    while f"f_{n + 1:04d}.png" in names:
        n += 1
    return n


def shot_media(proj: Project, shot: dict, fps=None) -> dict:
    """Find a shot's render and audio.
    {'video': Path|None, 'kind': 'file'|'frames'|None, 'audio': Path|None, 'partial': (have, want)|None}
    A frame folder with gaps or a missing tail (an interrupted render) is not a render: video is None and
    'partial' says how much exists, so the shot is reported and falls back instead of freezing on its last frame."""
    sid = shot["id"]
    video, kind, partial = None, None, None
    for ext in VIDEO_EXTS:
        f = proj.p("renders", f"{sid}.{ext}")
        if f.is_file():
            video, kind = f, "file"
            break
    if video is None:
        d = proj.p("renders", sid)
        if d.is_dir() and any(d.glob("f_[0-9][0-9][0-9][0-9]*.png")):
            want, have = _frame_count(shot["duration_s"], fps or _settings(proj)[0]), _frames_present(d)
            if have >= max(1, want - 1):              # one frame of rounding slack
                video, kind = d, "frames"
            else:
                partial = (have, want)
    audio = next((f for ext in AUDIO_EXTS if (f := proj.p("audio", f"{sid}.{ext}")).is_file()), None)
    return {"video": video, "kind": kind, "audio": audio, "partial": partial}


def _stat_sig(path: Path) -> list:
    st = path.stat()
    return [path.name, st.st_mtime_ns, st.st_size]


def _fingerprint(media: dict, shot: dict, frames: int, fps, size, card_context=None) -> str:
    """Hash of everything that affects the encoded clip. card_context is what a storyboard card draws
    besides the shot itself (the bible), so editing a character or location refreshes cached cards."""
    parts = {"frames": frames, "fps": fps, "size": list(size), "dur": shot["duration_s"]}
    if media["kind"] == "file":
        parts["video"] = _stat_sig(media["video"])
    elif media["kind"] == "frames":
        parts["video"] = [_stat_sig(f) for f in sorted(media["video"].glob("f_*.png"))]
    else:
        parts["card"] = [shot, card_context]
    if media["audio"]:
        parts["audio"] = _stat_sig(media["audio"])
    return hashlib.sha1(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


def _frames_pattern(d: Path) -> tuple[str, int]:
    """ffmpeg image2 pattern (a bare file name, to be used with cwd=d so a '%' in the folder path cannot
    be read as a format specifier) and start number for f_####.png files in d."""
    files = sorted(d.glob("f_[0-9][0-9][0-9][0-9]*.png"))
    first = files[0].stem[2:]
    return f"f_%0{len(first)}d.png", int(first)


def _cached_ok(clip: Path, key: Path, fp: str) -> bool:
    """A cached clip is reused only if its recipe is unchanged and it is still the size it was written at."""
    try:
        recipe, size = key.read_text().split()
        return recipe == fp and clip.stat().st_size == int(size)
    except (OSError, ValueError):
        return False


def _clear_leftovers(out_dir: Path, clip_dir: Path) -> None:
    """Remove temp files a killed run left behind (they are never reused)."""
    for pattern, base in (("enc_*", clip_dir), ("*.part.mkv", clip_dir), ("assemble_*", out_dir), ("*.part.mp4", out_dir)):
        for f in base.glob(pattern):
            shutil.rmtree(f, ignore_errors=True) if f.is_dir() else f.unlink(missing_ok=True)


# ----------------------------------------------------------------------------- one shot
def encode_shot(proj: Project, shot: dict, fallback_cards="animatic", out_path=None, frames=None) -> Path | None:
    """Encode one shot to a clip with uniform parameters, exactly shot['duration_s'] long.

    fallback_cards: 'animatic' draws a storyboard card when no render exists, 'skip' returns None,
    'strict' raises. `frames` overrides the frame count (assemble uses it to avoid rounding drift).
    """
    ffmpeg = _need("ffmpeg")
    fps, w, h = _settings(proj)
    media = shot_media(proj, shot)
    if media["video"] is None:
        if fallback_cards == "skip":
            return None
        if fallback_cards not in ("animatic", None):
            raise RuntimeError(f"no render for shot {shot['id']}")
    n = frames or _frame_count(shot["duration_s"], fps)
    secs = n / fps
    out = Path(out_path) if out_path else Path(tempfile.mkdtemp(prefix="shot_")) / f"{shot['id']}.mkv"
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=f"enc_{shot['id']}_", dir=out.parent)).resolve()
    try:
        cmd = [ffmpeg, "-y", "-v", "error"]
        cwd = None
        if media["kind"] == "file":
            cmd += ["-i", media["video"].resolve()]
        elif media["kind"] == "frames":
            pattern, start = _frames_pattern(media["video"])
            cwd = media["video"].resolve()
            cmd += ["-framerate", fps, "-start_number", start, "-i", pattern]
        else:
            from .storyboard import render_card       # lazy: needs Pillow
            card = tmp / "card.png"
            render_card(proj, shot, card, (w, h))
            cmd += ["-loop", "1", "-framerate", fps, "-i", card.resolve()]
        if media["audio"]:
            cmd += ["-i", media["audio"].resolve()]
        else:
            cmd += ["-f", "lavfi", "-i", f"anullsrc=r={SAMPLE_RATE}:cl=stereo"]
        vf = (f"fps={fps},scale={w}:{h}:force_original_aspect_ratio=decrease,"
              f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,format=yuv420p,"
              f"tpad=stop_mode=clone:stop_duration={secs + 1:.3f}")
        af = f"aresample={SAMPLE_RATE},aformat=channel_layouts=stereo,apad"
        cmd += ["-map", "0:v:0", "-map", "1:a:0", "-vf", vf, "-af", af, "-frames:v", n, "-t", f"{secs:.6f}",
                "-r", fps, "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
                "-c:a", "pcm_s16le", "-ar", SAMPLE_RATE, "-ac", 2, out.resolve()]
        _run(cmd, cwd=cwd)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out


# ----------------------------------------------------------------------------- whole movie
def assemble(proj: Project, fallback="animatic", strict=False, log=print) -> Path:
    """Encode every shot (cached), concatenate, mix in audio/music.*, write out/<slug>.mp4."""
    ffmpeg = _need("ffmpeg")
    _need("ffprobe")
    shots = proj.shots()
    if not shots:
        raise RuntimeError("no shots yet; run the shot-list stage first")
    fps, w, h = _settings(proj)
    media = {s["id"]: shot_media(proj, s, fps) for s in shots}
    missing = [sid for sid, m in media.items() if m["video"] is None]
    partial = {sid: m["partial"] for sid, m in media.items() if m["partial"]}
    for sid, (have, want) in list(partial.items())[:20]:
        log(f"assemble: warning: shot {sid} has only {have} of {want} rendered frames (interrupted render?); "
            "not using it. Re-run its render, or delete renders/" + sid + " to silence this")
    if len(partial) > 20:
        log(f"assemble: warning: ... and {len(partial) - 20} more shots with incomplete renders")
    if strict and missing:
        raise RuntimeError(f"{len(missing)} shot(s) have no complete render: " + ", ".join(missing[:20])
                           + (" ..." if len(missing) > 20 else ""))
    if fallback == "animatic" and missing:
        try:
            import PIL  # noqa: F401
        except ImportError:
            raise RuntimeError("Pillow is needed for animatic fallback cards (pip install pillow), or use fallback='skip'")

    slug = proj.load("project.json", default={}).get("slug") or proj.path.name
    out_dir = proj.p("out")
    clip_dir = out_dir / "clips"
    clip_dir.mkdir(parents=True, exist_ok=True)
    _clear_leftovers(out_dir, clip_dir)
    card_context = json.dumps(proj.load("bible.json", default={}), sort_keys=True) if missing else None

    clips, cum, done_frames = [], 0.0, 0
    n_real = n_card = n_audio = n_cached = 0
    for i, shot in enumerate(shots, 1):
        m = media[shot["id"]]
        cum += float(shot["duration_s"])
        if m["video"] is None and fallback == "skip":
            cum -= float(shot["duration_s"])
            continue
        want = round(cum * fps) - done_frames        # cumulative rounding: total stays within one frame
        n = max(1, want)
        done_frames += n
        clip = clip_dir / f"{shot['id']}.mkv"
        key = clip_dir / f"{shot['id']}.key"
        fp = _fingerprint(m, shot, n, fps, (w, h), card_context)
        if _cached_ok(clip, key, fp):
            n_cached += 1
        else:
            key.unlink(missing_ok=True)
            tmp_clip = clip.with_name(f"{shot['id']}.part.mkv")
            encode_shot(proj, shot, fallback, out_path=tmp_clip, frames=n)
            tmp_clip.replace(clip)
            key.write_text(f"{fp} {clip.stat().st_size}")           # the size catches a clip damaged later
        clips.append(clip)
        if m["kind"] == "file" and (got := _probe_duration(m["video"])) < float(shot["duration_s"]) - 0.5:
            log(f"assemble: warning: render of {shot['id']} is {got:.1f}s but the shot is {shot['duration_s']}s; "
                "its last frame is held to fill the time")
        n_real += m["video"] is not None
        n_card += m["video"] is None
        n_audio += m["audio"] is not None
        if i % 25 == 0 or i == len(shots):
            log(f"assemble: {i}/{len(shots)} shots ({n_cached} cached)")
    if not clips:
        raise RuntimeError("nothing to assemble: no shot has a render and fallback is 'skip'")

    total = done_frames / fps
    work = Path(tempfile.mkdtemp(prefix="assemble_", dir=out_dir))
    out = out_dir / f"{slug}.mp4"
    part = out_dir / f"{slug}.part.mp4"       # encode here, rename when whole: a kill never damages a good movie
    try:
        listing = work / "clips.txt"      # a list file, so 600+ shots never hit command-line limits
        listing.write_text("".join("file '{}'\n".format(str(c.resolve()).replace("'", "'\\''")) for c in clips))
        cmd = [ffmpeg, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", listing]
        music = next((f for ext in AUDIO_EXTS for f in [proj.p("audio", f"music.{ext}")] if f.is_file()), None)
        fade = min(2.0, total / 4)
        if music:
            cmd += ["-stream_loop", "-1", "-i", music, "-filter_complex",
                    f"[1:a]aresample={SAMPLE_RATE},aformat=channel_layouts=stereo,volume={MUSIC_LEVEL},"
                    f"atrim=0:{total:.3f},afade=t=in:d={fade:.2f},afade=t=out:st={total - fade:.3f}:d={fade:.2f}[m];"
                    f"[0:a][m]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[a]",
                    "-map", "0:v:0", "-map", "[a]"]
        else:
            cmd += ["-map", "0:v:0", "-map", "0:a:0"]
        cmd += ["-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", SAMPLE_RATE, "-ac", 2,
                "-t", f"{total:.3f}", "-movflags", "+faststart", part]
        log(f"assemble: concatenating {len(clips)} clips" + (" with music" if music else ""))
        _run(cmd)
        got = _probe_duration(part)
        if abs(got - total) > 0.5:
            raise RuntimeError(f"the movie came out {got:.1f}s long but the shots add up to {total:.1f}s; a clip in "
                               f"{clip_dir} is probably damaged. Delete that folder and assemble again")
        part.replace(out)
    finally:
        shutil.rmtree(work, ignore_errors=True)
        part.unlink(missing_ok=True)
    proj.save({"shots": len(shots), "real": n_real, "cards": n_card, "skipped": len(shots) - n_real - n_card},
              "out", "movie.json")
    log(f"assemble: wrote {out}")
    log(f"assemble: runtime {int(total // 60)}m{total % 60:04.1f}s | {n_real} real renders, "
        f"{n_card} fallback cards, {n_audio} shots with audio" + (", music mixed" if music else ""))
    return out


# ----------------------------------------------------------------------------- status
def status(proj: Project) -> dict:
    """Per-stage progress of a project. Safe on half-finished projects: never raises on missing files."""
    info = {"path": str(proj.path), "has_project": proj.has("project.json")}

    def safe(fn, default):
        try:
            return fn()
        except Exception:      # a corrupt or missing file is reported as absent, not a crash
            return default

    meta = safe(lambda: proj.load("project.json", default={}), {})
    info.update(title=meta.get("title") or proj.path.name, target_minutes=meta.get("minutes"))
    info["has_bible"] = proj.usable("bible.json", key="characters")
    info["has_outline"] = proj.usable("outline.json", key="sequences")
    seqs = safe(proj.sequences, []) if info["has_outline"] else []
    info["sequences_total"] = len(seqs)
    info["sequences_planned"] = sum(proj.usable("sequences", f"{s['id']}.json", key="scenes") for s in seqs)
    scenes = safe(lambda: proj.scenes(skip_damaged=True), [])
    info["scenes_total"] = len(scenes)
    info["scenes_with_shots"] = sum(proj.usable("scenes", f"{sc['id']}.json", key="shots") for sc in scenes)
    # files that exist but cannot be read: listed so they are not mistaken for finished work
    damaged = [f"bible.json"] if proj.has("bible.json") and not info["has_bible"] else []
    damaged += ["outline.json"] if proj.has("outline.json") and not info["has_outline"] else []
    damaged += [f"sequences/{s['id']}.json" for s in seqs
                if proj.has("sequences", f"{s['id']}.json") and not proj.usable("sequences", f"{s['id']}.json", key="scenes")]
    damaged += [f"scenes/{sc['id']}.json" for sc in scenes
                if proj.has("scenes", f"{sc['id']}.json") and not proj.usable("scenes", f"{sc['id']}.json", key="shots")]
    info["damaged"] = damaged
    shots = safe(lambda: proj.shots(skip_damaged=True), [])
    info["shots_total"] = len(shots)
    info["planned_seconds"] = round(sum(float(s.get("duration_s") or 0) for s in shots), 1)
    fps = safe(lambda: _settings(proj)[0], 24)
    media = [shot_media(proj, s, fps) for s in shots]
    info["shots_rendered"] = sum(m["video"] is not None for m in media)
    info["shots_incomplete"] = sum(m["partial"] is not None for m in media)
    info["shots_with_audio"] = sum(m["audio"] is not None for m in media)
    slug = meta.get("slug") or proj.path.name
    info["has_music"] = any(proj.has("audio", f"music.{e}") for e in AUDIO_EXTS)
    info["files"] = {
        "screenplay": proj.has("out", "screenplay.txt"),
        "storyboard": proj.has("out", "storyboard.html"),
        "animatic": proj.has("out", "animatic.mp4"),
        "blender project": proj.p("blender").is_dir() and any(proj.p("blender").iterdir()),
        "movie": proj.has("out", f"{slug}.mp4"),
    }
    # an output is out of date when the story (or, for the movie, a render or audio file) changed after it was made
    story = _newest(proj, "bible.json", "outline.json", "sequences", "scenes")
    media_changed = _newest(proj, "renders", "audio")
    made = {"screenplay": proj.p("out", "screenplay.txt"), "storyboard": proj.p("out", "storyboard.html"),
            "animatic": proj.p("out", "animatic.mp4"), "blender project": proj.p("blender", "render_all.sh"),
            "movie": proj.p("out", f"{slug}.mp4")}
    info["stale"] = [name for name, f in made.items()
                     if info["files"][name] and f.is_file()
                     and f.stat().st_mtime_ns < max(story, media_changed if name == "movie" else 0)]
    cut = safe(lambda: proj.load("out", "movie.json"), {})
    info["movie_preview"] = bool(info["files"]["movie"] and cut and cut.get("real", 0) < cut.get("shots", 0))
    info["next_step"] = _next_step(info)
    return info


def _newest(proj: Project, *rels: str) -> int:
    """Newest modification time (ns) among the given files, or folders and the files directly inside them."""
    newest = 0
    for rel in rels:
        base = proj.p(rel)
        if not base.exists():
            continue
        paths = [base]
        if base.is_dir():
            paths += list(base.iterdir())
        for p in paths:
            try:
                newest = max(newest, p.stat().st_mtime_ns)
            except OSError:
                pass
    return newest


def _next_step(i: dict) -> str:
    if not i["has_project"]:
        return "Start a project with your movie idea (no project.json found)."
    if i.get("damaged"):
        return ("Some files are damaged: " + ", ".join(i["damaged"][:5]) + ". Fix or delete them, then run `write` "
                "(add --force --only <scene id> to redo one scene).")
    if not i["has_bible"]:
        return "Write the story bible (characters, locations, look) from your idea."
    if not i["has_outline"]:
        return "Write the outline (the sequences that make up the movie)."
    if i["sequences_planned"] < i["sequences_total"]:
        return f"Plan scenes for the remaining {i['sequences_total'] - i['sequences_planned']} sequence(s)."
    if i["scenes_with_shots"] < i["scenes_total"]:
        return f"Write shot lists for the remaining {i['scenes_total'] - i['scenes_with_shots']} scene(s)."
    f = i["files"]
    if not f["storyboard"] or not f["screenplay"]:
        return "Generate the screenplay and storyboard so you can review the story."
    if not f["animatic"]:
        return "Build the animatic (timed storyboard video) to check pacing."
    if not f["blender project"]:
        return "Generate the Blender project so the shots can be rendered."
    if i["shots_rendered"] < i["shots_total"]:
        return (f"Render the remaining {i['shots_total'] - i['shots_rendered']} shot(s) with Blender "
                "(or assemble now to preview with storyboard cards standing in).")
    if not f["movie"] or i.get("movie_preview"):
        return "Everything is rendered: assemble the final movie."
    if i.get("stale"):
        return "Out of date (the story or renders changed since): re-run " + ", ".join(i["stale"]) + "."
    return "Done. Add voice/music audio files and re-assemble to refine the movie."


def format_status(info: dict) -> str:
    """Human-readable status report."""
    stale = set(info.get("stale", []))

    def mark(ok, name=None):
        return "[ ]" if not ok else "[~]" if name in stale else "[x]"

    plan_min = info["planned_seconds"] / 60
    tgt = info.get("target_minutes")
    runtime = f"{plan_min:.1f} min planned" + (f" (target {tgt} min)" if tgt else "")
    f = info["files"]
    lines = [
        f"Project: {info['title']}  ({info['path']})",
        f"  {mark(info['has_bible'])} story bible",
        f"  {mark(info['has_outline'])} outline",
        f"  {mark(info['sequences_total'] and info['sequences_planned'] == info['sequences_total'])} sequences planned: "
        f"{info['sequences_planned']}/{info['sequences_total']}",
        f"  {mark(info['scenes_total'] and info['scenes_with_shots'] == info['scenes_total'])} scenes with shot lists: "
        f"{info['scenes_with_shots']}/{info['scenes_total']}",
        f"      shots: {info['shots_total']}, {runtime}",
        f"  {mark(f['screenplay'], 'screenplay')} screenplay   {mark(f['storyboard'], 'storyboard')} storyboard   "
        f"{mark(f['animatic'], 'animatic')} animatic   {mark(f['blender project'], 'blender project')} blender project",
        f"  {mark(info['shots_total'] and info['shots_rendered'] == info['shots_total'])} shots rendered: "
        f"{info['shots_rendered']}/{info['shots_total']}",
        f"  {mark(info['shots_with_audio'])} shots with audio: {info['shots_with_audio']}/{info['shots_total']}"
        + ("  (music track found)" if info["has_music"] else ""),
        f"  {'[~]' if f['movie'] and info.get('movie_preview') else mark(f['movie'], 'movie')} "
        + ("movie (preview: storyboard cards stand in for unrendered shots)" if f["movie"] and info.get("movie_preview")
           else "final movie"),
        f"Next step: {info['next_step']}",
    ]
    if info.get("shots_incomplete"):
        lines.insert(-1, f"  [!] {info['shots_incomplete']} shot(s) have an incomplete render (interrupted?); they count as not rendered")
    if stale:
        lines.insert(-1, "  [~] out of date (made before the latest story or render changes): " + ", ".join(sorted(stale)))
    if info.get("damaged"):
        lines.insert(-1, "  [!] damaged files: " + ", ".join(info["damaged"][:8]))
    return "\n".join(lines)
