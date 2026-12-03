"""Regression tests for the defects found in review round 1 (writer, CLI, parsing, assembly, status)."""

import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from director import assemble as A
from director import cli, model, script_out, storyboard, writer
from director.llm import BadReply, LLMError, Truncated, extract_json
from director.mock import MockClient
from director.model import (Project, ProjectFileError, ValidationError, check_bible, check_outline,
                            check_scene_list, check_shot_list, fps_of, slugify)

ROOT = Path(__file__).resolve().parent.parent
HAVE_MEDIA = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
try:
    import PIL  # noqa: F401
except ImportError:
    HAVE_MEDIA = False
quiet = lambda *a: None  # noqa: E731


class Recorder:
    """Wraps a client and remembers every call as (stage, prompt, context)."""
    name = "recorder"

    def __init__(self, inner=None):
        self.inner, self.calls = inner or MockClient(), []

    def generate(self, stage, system, prompt, context):
        self.calls.append((stage, prompt, context))
        return self.inner.generate(stage, system, prompt, context)

    def stages(self):
        return [c[0] for c in self.calls]


def make_project(root: Path, minutes=3, write=True, **extra) -> Project:
    root.mkdir(parents=True, exist_ok=True)
    meta = {"slug": root.name, "title": "", "idea": "a fox finds a whale", "minutes": minutes,
            "audience": "family", "style": "stylized 3D", "fps": 12, "resolution": [320, 180]}
    meta.update(extra)
    (root / "project.json").write_text(json.dumps(meta))
    proj = Project(root)
    if write:
        writer.write_all(proj, MockClient(), log=quiet)
    return proj


class TempCase(unittest.TestCase):
    def tmp(self) -> Path:
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        return d


# ----------------------------------------------------------------------------- writer
class WriterTargeting(TempCase):
    def test_only_with_force_never_redoes_bible_or_outline(self):
        proj = make_project(self.tmp() / "p", minutes=12)
        before = (proj.p("bible.json").read_bytes(), proj.p("outline.json").read_bytes())
        rec = Recorder()
        writer.write_all(proj, rec, log=quiet, force=True, only="s02_c02")
        self.assertEqual(rec.stages(), ["shots"])                 # one scene, nothing else
        self.assertEqual(before, (proj.p("bible.json").read_bytes(), proj.p("outline.json").read_bytes()))

    def test_only_sequence_with_force_replans_just_that_sequence(self):
        proj = make_project(self.tmp() / "p", minutes=12)
        rec = Recorder()
        writer.write_all(proj, rec, log=quiet, force=True, only="s02")
        self.assertEqual(rec.stages()[0], "scenes")
        self.assertEqual(rec.stages().count("scenes"), 1)
        self.assertNotIn("bible", rec.stages())
        self.assertNotIn("outline", rec.stages())

    def test_unknown_only_is_an_error(self):
        proj = make_project(self.tmp() / "p")
        with self.assertRaises(ValueError) as cm:
            writer.write_all(proj, MockClient(), log=quiet, only="s99")
        self.assertIn("s99", str(cm.exception))
        for stage in ("sequences", "shots"):
            with self.assertRaises(ValueError):
                writer.write_all(proj, MockClient(), stages=[stage], log=quiet, only="s99_c99")

    def test_forcing_outline_moves_stale_downstream_files_aside(self):
        proj = make_project(self.tmp() / "p")
        writer.write_outline(proj, MockClient(), log=quiet, force=True)
        self.assertFalse(proj.p("sequences").exists())
        self.assertFalse(proj.p("scenes").exists())
        archived = list(proj.p("previous").glob("*/scenes/*.json"))
        self.assertTrue(archived)                                # nothing lost
        writer.write_all(proj, MockClient(), log=quiet)          # resume rebuilds against the new outline
        self.assertTrue(proj.shots())

    def test_replanned_sequence_drops_its_old_shot_lists(self):
        proj = make_project(self.tmp() / "p")
        old = proj.scenes()[0]["id"]
        writer.write_sequences(proj, MockClient(), log=quiet, force=True, only="s01")
        self.assertFalse(proj.has("scenes", f"{old}.json"))
        self.assertTrue(list(proj.p("previous").glob(f"*/scenes/{old}.json")))

    def test_scene_planning_gets_a_story_so_far(self):
        proj = make_project(self.tmp() / "p", minutes=12, write=False)
        rec = Recorder()
        writer.write_all(proj, rec, stages=["bible", "outline", "sequences"], log=quiet)
        previous = [c[2]["previous"] for c in rec.calls if c[0] == "scenes"]
        self.assertEqual(previous[0], [])                        # nothing before the first sequence
        self.assertTrue(previous[1])                             # but the second sequence sees the first
        self.assertTrue(all(n["title"] and n["summary"] for n in previous[1]))
        self.assertIn(previous[1][0]["title"], [c[1] for c in rec.calls if c[0] == "scenes"][1])

    def test_default_title_is_invented_not_the_idea(self):
        d = self.tmp()
        args = cli.build_parser().parse_args(["new", "a lighthouse keeper's cat rescues a lost whale", "--slug", "w"])
        old = os.environ.get("DIRECTOR_HOME")
        os.environ["DIRECTOR_HOME"] = str(d)
        try:
            proj = cli.cmd_new(args)
        finally:
            os.environ.pop("DIRECTOR_HOME") if old is None else os.environ.update(DIRECTOR_HOME=old)
        self.assertEqual(proj.meta["title"], "")
        rec = Recorder()
        writer.write_bible(proj, rec, log=quiet)
        self.assertIn("Invent a title", rec.calls[0][1])
        self.assertNotIn("keep it", rec.calls[0][1])
        # a title the user chose is kept
        proj2 = make_project(d / "q", write=False, title="Whale Song")
        rec = Recorder()
        writer.write_bible(proj2, rec, log=quiet)
        self.assertIn("TITLE (keep it): Whale Song", rec.calls[0][1])

    def test_minutes_must_be_sane_in_project_json(self):
        for bad in (0, -5, float("nan"), None, "ten"):
            proj = make_project(self.tmp() / "p", minutes=bad, write=False)
            writer.write_bible(proj, MockClient(), log=quiet)
            with self.assertRaises(ValueError):
                writer.write_outline(proj, MockClient(), log=quiet)


class RetryBehaviour(TempCase):
    def test_truncated_reply_is_retried_and_asks_for_shorter(self):
        proj = make_project(self.tmp() / "p", write=False)
        mock = MockClient()
        prompts = []

        class Cutoff:
            name = "cutoff"
            n = 0

            def generate(self, stage, system, prompt, ctx):
                prompts.append(prompt)
                self.n += 1
                if self.n == 1:
                    raise Truncated("reply was cut off (max_tokens)", '{"title": "Half')
                return mock.generate(stage, system, prompt, ctx)

        writer.write_bible(proj, Cutoff(), log=quiet)
        self.assertEqual(len(prompts), 2)
        self.assertIn("much shorter", prompts[1])
        self.assertTrue(proj.has("bible.json"))

    def test_retry_shows_the_rejected_answer(self):
        proj = make_project(self.tmp() / "p", write=False)
        mock, prompts = MockClient(), []
        bad = {"title": "Bad Bible", "logline": "x", "characters": [], "locations": []}

        class OneBad:
            name = "onebad"
            n = 0

            def generate(self, stage, system, prompt, ctx):
                prompts.append(prompt)
                self.n += 1
                return bad if self.n == 1 else mock.generate(stage, system, prompt, ctx)

        writer.write_bible(proj, OneBad(), log=quiet)
        self.assertIn("YOUR PREVIOUS ANSWER", prompts[1])
        self.assertIn("Bad Bible", prompts[1])
        self.assertIn("at least one character", prompts[1])

    def test_oddly_shaped_reply_is_retried_not_a_traceback(self):
        proj = make_project(self.tmp() / "p", write=False)
        mock = MockClient()
        good = mock.generate("bible", "", "", {"idea": "x", "minutes": 3})

        class Odd:
            name = "odd"
            n = 0

            def generate(self, stage, system, prompt, ctx):
                self.n += 1
                return {**good, "themes": None, "characters": 5} if self.n == 1 else good

        writer.write_bible(proj, Odd(), log=quiet)
        self.assertTrue(proj.has("bible.json"))


class ParsingAndValidation(unittest.TestCase):
    def test_extract_json_with_braces_in_chatter(self):
        self.assertEqual(extract_json('{"a":1} hope {this} helps'), {"a": 1})
        self.assertEqual(extract_json('Sure {ok}! {"a":1}'), {"a": 1})
        self.assertEqual(extract_json('```json\n{"a": "x ``` y"}\n```'), {"a": "x ``` y"})
        with self.assertRaises(BadReply):
            extract_json('[{"a":1},{"b":2}]')               # a list is not the object we asked for

    def test_bad_reply_keeps_the_text(self):
        with self.assertRaises(BadReply) as cm:
            extract_json("{nope")
        self.assertEqual(cm.exception.reply, "{nope")
        self.assertTrue(issubclass(Truncated, BadReply))

    def test_null_and_odd_types_are_validation_errors_not_crashes(self):
        good = MockClient()._bible({"idea": "x", "minutes": 3})
        for key, bad in (("themes", None), ("themes", "abc"), ("characters", 5)):
            d = {**good, key: bad}
            try:
                out = check_bible(d)
                self.assertEqual(out["themes"], [])                 # None means "none given"
            except ValidationError as e:
                self.assertIn(key, " ".join(e.problems))
        with self.assertRaises(ValidationError):
            check_bible({**good, "style": {"palette": None, "look": "x"}, "themes": "abc"})
        bible = check_bible(good)
        outline = check_outline({"sequences": [{"title": "A", "summary": "s"}]}, bible)
        seq = outline["sequences"][0]
        loc = bible["locations"][0]["id"]
        with self.assertRaises(ValidationError):
            check_scene_list({"scenes": [{"title": "T", "location_id": loc, "beats": "one beat"}]}, bible, seq)
        with self.assertRaises(ValidationError):
            check_scene_list({"scenes": [{"title": "T", "location_id": loc, "beats": ["b"], "character_ids": 5}]}, bible, seq)
        with self.assertRaises(ValidationError):
            check_outline({"sequences": [{"title": "A", "summary": "s", "character_ids": "ab"}]}, bible)

    def test_common_model_spellings_are_understood(self):
        bible = check_bible(MockClient()._bible({"idea": "x", "minutes": 3}))
        cid = bible["characters"][0]["id"]
        shot = {"size": "Medium Shot", "angle": "Low angle", "movement": "DOLLY_IN", "action": "x",
                "dialogue": [{"character": "Narrator", "line": "Once upon a time"},
                             {"character": cid, "line": "hi"}]}
        out = check_shot_list({"shots": [shot, {**shot, "size": "Close-Up", "angle": "Eye level", "movement": "Static"}]},
                              bible, {"id": "s01_c01"})["shots"]
        self.assertEqual((out[0]["size"], out[0]["angle"], out[0]["movement"]), ("MEDIUM", "LOW", "PUSH_IN"))
        self.assertEqual((out[1]["size"], out[1]["angle"], out[1]["movement"]), ("CLOSE", "EYE", "STATIC"))
        self.assertEqual(out[0]["dialogue"][0]["character"], "narrator")
        with self.assertRaises(ValidationError):                         # a real stranger is still rejected
            check_shot_list({"shots": [{**shot, "dialogue": [{"character": "stranger", "line": "hi"}]}]}, bible,
                            {"id": "s01_c01"})

    def test_slugify_folds_accents(self):
        self.assertEqual(slugify("Café Zürich 猫 & Co"), "cafe-zurich-co")
        self.assertEqual(slugify("猫", "movie"), "movie")

    def test_fps_keeps_fractions(self):
        self.assertEqual(fps_of({"fps": 23.976}), 23.976)
        self.assertEqual(fps_of({"fps": 24.0}), 24)
        self.assertEqual(fps_of({}, {"fps": 30}), 30)
        self.assertEqual(fps_of({"fps": "nan"}, {"fps": -1}), 24)


class VoiceLinesCsv(TempCase):
    def test_formula_cells_are_neutralised(self):
        proj = make_project(self.tmp() / "p")
        bible = proj.bible
        bible["characters"][0]["name"] = "=cmd|' /C calc'!A0"
        bible["characters"][0]["voice"] = "+SUM(1)"
        proj.save(bible, "bible.json")
        cid = bible["characters"][0]["id"]
        sid = proj.scenes()[0]["id"]
        data = proj.load("scenes", f"{sid}.json")
        data["shots"][0]["dialogue"] = [{"character": cid, "line": "-Wait! @home"}]
        proj.save(data, "scenes", f"{sid}.json")
        with script_out.write_voice_lines(proj).open(encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        row = next(r for r in rows if r["character_id"] == cid)
        for col in ("character_name", "voice", "line"):
            self.assertFalse(row[col][0] in "=+-@", f"{col}: {row[col]}")
        self.assertIn("calc", row["character_name"])                # the text is still there


# ----------------------------------------------------------------------------- damaged files
class DamagedFiles(TempCase):
    def damage(self, content):
        proj = make_project(self.tmp() / "p")
        sid = proj.scenes()[0]["id"]
        proj.p("scenes", f"{sid}.json").write_text(content)
        return proj, sid

    def test_error_names_the_file_and_status_flags_it(self):
        for content in ('{"scene_id":', "", '{"x": 1}'):
            proj, sid = self.damage(content)
            with self.assertRaises(ProjectFileError) as cm:
                proj.shots()
            self.assertIn(f"{sid}.json", str(cm.exception))
            info = A.status(proj)
            self.assertEqual(info["damaged"], [f"scenes/{sid}.json"])
            self.assertLess(info["scenes_with_shots"], info["scenes_total"])
            self.assertIn("damaged", A.format_status(info))
            self.assertIn("damaged", info["next_step"])

    def test_cli_script_prints_one_line_not_a_traceback(self):
        proj, sid = self.damage('{"x": 1}')
        r = subprocess.run([sys.executable, "-m", "director", "-p", str(proj.path), "script"], cwd=ROOT,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn(f"{sid}.json", r.stderr)

    def test_write_resume_redoes_a_damaged_file(self):
        for content in ('{"scene_id":', ""):
            proj, sid = self.damage(content)
            rec = Recorder()
            writer.write_all(proj, rec, log=quiet)
            self.assertEqual(rec.stages(), ["shots"])
            self.assertTrue(proj.usable("scenes", f"{sid}.json", key="shots"))
            self.assertTrue(proj.shots())


# ----------------------------------------------------------------------------- CLI
class CliBehaviour(TempCase):
    def run_cli(self, *args, home=None, cwd=None, script=False, env=None):
        e = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "DIRECTOR_HOME")}
        if home is not None:
            e["DIRECTOR_HOME"] = str(home)
        e.update(env or {})
        cmd = ["bash", str(ROOT / "director.sh")] if script else [sys.executable, "-m", "director"]
        return subprocess.run(cmd + list(args), cwd=cwd or ROOT, env=e, capture_output=True, text=True)

    def test_relative_paths_resolve_from_the_users_folder(self):
        work = self.tmp()
        r = self.run_cli("new", "a cat", "--slug", "rs", "--minutes", "3", home="projs", cwd=work, script=True,
                         env={"DIRECTOR_HOME": "projs"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((work / "projs" / "rs" / "project.json").is_file())
        self.assertFalse((ROOT / "projs").exists())               # nothing leaked into the tool folder
        r = self.run_cli("-p", "rs", "status", cwd=work, script=True, env={"DIRECTOR_HOME": "projs"})
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.run_cli("-p", "projs/rs", "status", cwd=work, script=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_minutes_must_be_a_sane_number(self):
        home = self.tmp()
        for bad in ("nan", "0", "-5", "inf", "100000", "abc"):
            r = self.run_cli("new", "x", "--minutes", bad, "--slug", "m", home=home)
            self.assertEqual(r.returncode, 2, bad)
            self.assertIn("minutes", r.stderr)
            self.assertNotIn("Traceback", r.stderr)
        self.assertFalse((home / "m").exists())

    def test_only_typo_fails_loudly(self):
        home = self.tmp()
        self.run_cli("new", "a cat", "--slug", "c", "--minutes", "3", home=home)
        self.assertEqual(self.run_cli("-p", "c", "write", "--mock", home=home).returncode, 0)
        r = self.run_cli("-p", "c", "write", "--stage", "shots", "--only", "s99", "--mock", home=home)
        self.assertEqual(r.returncode, 1)
        self.assertIn("s99", r.stderr)
        self.assertNotIn("->", r.stdout)                          # no success lines

    def test_non_latin_titles_get_distinct_folders(self):
        home = self.tmp()
        self.assertIn("'movie'", self.run_cli("new", "猫", home=home).stdout)
        self.assertIn("'movie-2'", self.run_cli("new", "犬", home=home).stdout)
        self.assertEqual(self.run_cli("new", "犬", "--slug", "movie", home=home).returncode, 1)   # explicit slug still refuses
        self.assertIn("'cafe-zurich'", self.run_cli("new", "x", "--title", "Café Zürich", home=home).stdout)

    def test_make_without_key_leaves_no_half_made_project(self):
        home = self.tmp()
        r = self.run_cli("make", "a cat", "--slug", "nk", home=home)
        self.assertEqual(r.returncode, 1)
        self.assertIn("ANTHROPIC_API_KEY", r.stderr)
        self.assertFalse((home / "nk").exists())
        again = self.run_cli("make", "a cat", "--slug", "nk", "--mock", "--minutes", "1", home=home)   # same slug now works
        self.assertEqual(again.returncode, 0, again.stderr)


# ----------------------------------------------------------------------------- media
def ff(*args):
    subprocess.run(["ffmpeg", "-y", "-v", "error", *[str(a) for a in args]], check=True)


def probe_frames(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
                        "stream=nb_read_frames", "-of", "default=nw=1:nk=1", str(path)], capture_output=True, text=True)
    return int(r.stdout.strip())


@unittest.skipUnless(HAVE_MEDIA, "needs ffmpeg and Pillow")
class MediaRegressions(TempCase):
    def setUp(self):
        self.proj = make_project(self.tmp() / "p")
        self.shots = self.proj.shots()

    def frames_for(self, shot, n=None, root=None):
        d = (root or self.proj.p("renders")) / shot["id"]
        n = n if n is not None else round(shot["duration_s"] * 12)
        plain = self.tmp()                                        # ffmpeg itself cannot write into a '%' path
        ff("-f", "lavfi", "-i", "smptebars=size=160x90:rate=12", "-frames:v", n, plain / "f_%04d.png")
        shutil.copytree(plain, d, dirs_exist_ok=True)
        return d

    def test_incomplete_frame_sequence_is_not_a_render(self):
        shot = self.shots[0]
        d = self.frames_for(shot)
        self.assertEqual(A.shot_media(self.proj, shot)["kind"], "frames")
        (d / "f_0005.png").unlink()                               # a gap: ffmpeg would freeze at frame 4
        m = A.shot_media(self.proj, shot)
        self.assertIsNone(m["video"])
        self.assertEqual(m["partial"][0], 4)
        info = A.status(self.proj)
        self.assertEqual(info["shots_rendered"], 0)
        self.assertEqual(info["shots_incomplete"], 1)
        self.assertIn("incomplete render", A.format_status(info))
        with self.assertRaises(RuntimeError) as cm:
            A.assemble(self.proj, strict=True, log=quiet)
        self.assertIn(shot["id"], str(cm.exception))
        logs = []
        A.assemble(self.proj, log=logs.append)
        self.assertTrue(any("warning" in x and shot["id"] in x for x in logs))
        # an interrupted render (only the first frames) is the same
        shutil.rmtree(d)
        self.frames_for(shot, n=3)
        self.assertIsNone(A.shot_media(self.proj, shot)["video"])

    def test_percent_sign_in_project_path(self):
        root = self.tmp() / "my proj 100%"
        proj = make_project(root)
        shot = proj.shots()[0]
        self.frames_for(shot, root=proj.p("renders"))
        out = A.encode_shot(proj, shot, "skip")
        self.assertIsNotNone(out)
        self.assertAlmostEqual(probe_frames(out), round(shot["duration_s"] * 12), delta=1)
        shutil.rmtree(out.parent, ignore_errors=True)

    def test_fractional_fps_is_kept(self):
        proj = make_project(self.tmp() / "p2", fps=23.976)
        self.assertEqual(A._settings(proj)[0], 23.976)
        self.assertEqual(A._settings(self.proj)[0], 12)

    def test_cached_cards_follow_the_bible(self):
        A.assemble(self.proj, log=quiet)
        logs = []
        A.assemble(self.proj, log=logs.append)
        self.assertTrue(any(f"({len(self.shots)} cached)" in x for x in logs), logs)
        bible = self.proj.bible
        bible["characters"][0]["name"] = "Renamed Hero"
        self.proj.save(bible, "bible.json")
        logs = []
        A.assemble(self.proj, log=logs.append)
        self.assertTrue(any("(0 cached)" in x for x in logs), logs)

    def test_damaged_cached_clip_is_re_encoded(self):
        out = A.assemble(self.proj, log=quiet)
        good = probe_frames(out)
        clip = self.proj.p("out", "clips", f"{self.shots[1]['id']}.mkv")
        clip.write_bytes(clip.read_bytes()[:1000])
        out = A.assemble(self.proj, log=quiet)
        self.assertEqual(probe_frames(out), good)

    def test_final_length_is_checked(self):
        real = A._probe_duration
        A._probe_duration = lambda p: 1.0
        self.addCleanup(setattr, A, "_probe_duration", real)
        with self.assertRaises(RuntimeError) as cm:
            A.assemble(self.proj, log=quiet)
        self.assertIn("damaged", str(cm.exception))
        self.assertFalse(list(self.proj.p("out").glob("*.part.mp4")))

    def test_killed_run_leftovers_are_cleaned_and_good_movie_survives(self):
        out = A.assemble(self.proj, log=quiet)
        before = out.read_bytes()
        clips = self.proj.p("out", "clips")
        (clips / "enc_s01_c01_001_dead").mkdir()
        (clips / "s01_c01_001.part.mkv").write_bytes(b"junk")
        (self.proj.p("out") / "t.part.mp4").write_bytes(b"junk")
        real = A._run
        calls = {"n": 0}

        def failing(cmd, cwd=None):
            calls["n"] += 1
            Path(str(cmd[-1])).write_bytes(b"partial")           # ffmpeg dies after starting to write
            raise RuntimeError("killed")

        A._run = failing
        self.addCleanup(setattr, A, "_run", real)
        shot = self.shots[0]
        (self.proj.p("audio")).mkdir(exist_ok=True)
        ff("-f", "lavfi", "-i", "sine=frequency=330:duration=1", self.proj.p("audio", f"{shot['id']}.wav"))
        with self.assertRaises(RuntimeError):
            A.assemble(self.proj, log=quiet)
        A._run = real
        self.assertEqual(out.read_bytes(), before)                 # the previous movie was never touched
        A.assemble(self.proj, log=quiet)
        self.assertEqual(list(clips.glob("enc_*")), [])
        self.assertEqual(list(clips.glob("*.part.mkv")), [])
        self.assertEqual(list(self.proj.p("out").glob("*.part.mp4")), [])

    def test_animatic_is_written_atomically_and_reports_progress(self):
        logs = []
        out = storyboard.write_animatic(self.proj, log=logs.append)
        self.assertTrue(out.is_file())
        self.assertGreater(probe_frames(out), 0)
        self.assertTrue(any("% encoded" in x for x in logs), logs)
        before = out.read_bytes()
        real = storyboard._run_with_progress

        def failing(cmd, total, log, label):
            Path(cmd[-1]).write_bytes(b"half a movie")
            raise RuntimeError("ffmpeg killed")

        storyboard._run_with_progress = failing
        self.addCleanup(setattr, storyboard, "_run_with_progress", real)
        with self.assertRaises(RuntimeError):
            storyboard.write_animatic(self.proj, log=quiet)
        self.assertEqual(out.read_bytes(), before)
        self.assertEqual(list(self.proj.p("out").glob("animatic.part.*")), [])
        self.assertEqual([p for p in self.proj.p("out").glob("animatic_*")], [])

    def test_status_flags_preview_movie_and_stale_outputs(self):
        proj = self.proj
        script_out.write_screenplay(proj)
        A.assemble(proj, log=quiet)
        info = A.status(proj)
        self.assertTrue(info["files"]["movie"])
        self.assertTrue(info["movie_preview"])
        text = A.format_status(info)
        self.assertIn("preview", text)
        self.assertNotIn("final movie", text)
        # change the story after the outputs were made
        sid = proj.scenes()[0]["id"]
        data = proj.load("scenes", f"{sid}.json")
        os.utime(proj.p("out", "screenplay.txt"), (1, 1))
        proj.save(data, "scenes", f"{sid}.json")
        info = A.status(proj)
        self.assertIn("screenplay", info["stale"])
        self.assertIn("[~] screenplay", A.format_status(info))
        # a movie with every shot rendered is a final movie
        for s in self.shots:
            self.frames_for(s)
        A.assemble(proj, log=quiet)
        info = A.status(proj)
        self.assertFalse(info["movie_preview"])
        self.assertIn("[x] final movie", A.format_status(info))


if __name__ == "__main__":
    unittest.main()
