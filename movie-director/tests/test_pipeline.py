"""Pipeline tests: validators, JSON extraction, writer retry/resume, mock content, CLI end to end."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from director import model
from director.llm import BadReply, extract_json, make_client, LLMError
from director.mock import MockClient
from director.model import (Project, ValidationError, check_bible, check_outline, check_scene_list,
                            check_shot_list)
from director.writer import write_all, write_shots

ROOT = Path(__file__).resolve().parent.parent
HAVE_MEDIA = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
try:
    import PIL  # noqa: F401
except ImportError:
    HAVE_MEDIA = False

BIBLE = {
    "title": "Test", "logline": "A test.",
    "characters": [{"name": "Bo Fox", "look": "orange fox", "color": "#d9822b", "height_m": 1.0},
                   {"name": "Ana", "look": "blue hippo"}],
    "locations": [{"name": "Big Harbor", "description": "a harbor", "setting": "ext"}],
}


def good_bible():
    return check_bible(json.loads(json.dumps(BIBLE)))


def make_project(root: Path, minutes=3, **extra) -> Project:
    root.mkdir(parents=True, exist_ok=True)
    meta = {"slug": root.name, "title": "T", "idea": "a fox finds a whale", "minutes": minutes,
            "audience": "family", "style": "stylized 3D", "fps": 12, "resolution": [320, 180]}
    meta.update(extra)
    (root / "project.json").write_text(json.dumps(meta))
    return Project(root)


class Validators(unittest.TestCase):
    def test_bible_good_and_normalized(self):
        b = good_bible()
        self.assertEqual([c["id"] for c in b["characters"]], ["bo-fox", "ana"])
        self.assertEqual(b["locations"][0]["setting"], "EXT")
        self.assertEqual(b["characters"][1]["color"], "#c8a06e")      # missing color gets a default

    def test_bible_bad(self):
        with self.assertRaises(ValidationError) as cm:
            check_bible({"title": "x", "characters": [], "locations": []})
        text = " ".join(cm.exception.problems)
        self.assertIn("logline", text)
        self.assertIn("character", text)
        self.assertIn("location", text)
        with self.assertRaises(ValidationError):
            check_bible("not a dict")

    def test_outline(self):
        b = good_bible()
        ok = check_outline({"sequences": [{"title": "A", "summary": "s", "character_ids": ["Bo Fox"],
                                           "location_ids": ["big-harbor"]}]}, b)
        self.assertEqual(ok["sequences"][0]["id"], "s01")
        self.assertEqual(ok["sequences"][0]["character_ids"], ["bo-fox"])
        for bad in ({}, {"sequences": []},
                    {"sequences": [{"title": "A", "summary": "s", "character_ids": ["ghost"]}]}):
            with self.assertRaises(ValidationError):
                check_outline(bad, b)

    def test_scene_list(self):
        b, seq = good_bible(), {"id": "s01"}
        ok = check_scene_list({"scenes": [{"title": "T", "location_id": "big-harbor", "lighting": "golden hour",
                                           "character_ids": ["ana"], "beats": ["a"]}]}, b, seq)
        self.assertEqual(ok["scenes"][0]["id"], "s01_c01")
        self.assertEqual(ok["scenes"][0]["time_of_day"], "GOLDEN_HOUR")
        with self.assertRaises(ValidationError) as cm:
            check_scene_list({"scenes": [{"title": "T", "location_id": "nowhere", "beats": []}]}, b, seq)
        self.assertEqual(len(cm.exception.problems), 2)       # unknown location + no beats
        with self.assertRaises(ValidationError):
            check_scene_list({"scenes": []}, b, seq)

    def test_shot_list_normalizes_enums(self):
        b, scene = good_bible(), {"id": "s01_c01", "time_of_day": "NIGHT"}
        out = check_shot_list({"shots": [{"size": "medium close", "angle": "birds-eye", "movement": "push in",
                                          "action": "x", "characters_in_frame": ["ana"]}]}, b, scene)
        s = out["shots"][0]
        self.assertEqual((s["size"], s["angle"], s["movement"]), ("MEDIUM_CLOSE", "BIRDS_EYE", "PUSH_IN"))
        self.assertEqual(s["lighting"], "NIGHT")              # inherits the scene's lighting
        self.assertEqual(s["id"], "s01_c01_001")

    def test_shot_list_bad(self):
        b, scene = good_bible(), {"id": "s01_c01"}
        with self.assertRaises(ValidationError) as cm:
            check_shot_list({"shots": [{"size": "HUGE", "action": "x", "characters_in_frame": ["zed"]}]}, b, scene)
        text = " ".join(cm.exception.problems)
        self.assertIn("size", text)
        self.assertIn("unknown character", text)
        with self.assertRaises(ValidationError):
            check_shot_list({"shots": [{"size": "WIDE"}]}, b, scene)          # no action

    def test_dialogue_forces_duration(self):
        b, scene = good_bible(), {"id": "s01_c01"}
        line = " ".join(["word"] * 25)                          # 10 s at 2.5 words/s
        s = check_shot_list({"shots": [{"size": "CLOSE", "action": "x", "duration_s": 2,
                                        "dialogue": [{"character": "ana", "line": line}]}]}, b, scene)["shots"][0]
        self.assertGreaterEqual(s["duration_s"], 10.0)
        s2 = check_shot_list({"shots": [{"size": "CLOSE", "action": "x", "duration_s": 3}]}, b, scene)["shots"][0]
        self.assertEqual(s2["duration_s"], 3.0)


class ExtractJson(unittest.TestCase):
    def test_plain_fenced_and_chatter(self):
        self.assertEqual(extract_json('{"a": 1}'), {"a": 1})
        self.assertEqual(extract_json('Here:\n```json\n{"a": {"b": 2}}\n```\nEnjoy'), {"a": {"b": 2}})
        self.assertEqual(extract_json('Sure! {"a": 1} hope that helps'), {"a": 1})

    def test_garbage(self):
        for bad in ("", "no json here", "{not json}", "}{"):
            with self.assertRaises(BadReply):
                extract_json(bad)

    def test_make_client_needs_key(self):
        old = os.environ.pop("ANTHROPIC_API_KEY", None)
        try:
            with self.assertRaises(LLMError):
                make_client()
            self.assertEqual(make_client(mock=True).name, "mock")
        finally:
            if old:
                os.environ["ANTHROPIC_API_KEY"] = old


class CountingClient:
    """Wraps MockClient; counts calls; optionally breaks the first answer for chosen stages."""
    name = "fake"

    def __init__(self, break_first=()):
        self.inner, self.calls, self.prompts = MockClient(), [], []
        self.break_first, self.seen = set(break_first), set()

    def generate(self, stage, system, prompt, context):
        self.calls.append(stage)
        self.prompts.append(prompt)
        if stage in self.break_first and stage not in self.seen:
            self.seen.add(stage)
            return {"nonsense": True} if stage != "shots" else {"shots": [{"size": "HUGE", "action": "x"}]}
        return self.inner.generate(stage, system, prompt, context)


class Writer(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.proj = make_project(self.tmp / "p", minutes=3)
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.quiet = lambda *a: None

    def test_retry_with_problems(self):
        client = CountingClient(break_first=["bible", "outline", "scenes", "shots"])
        write_all(self.proj, client, log=self.quiet)
        self.assertTrue(self.proj.shots())
        # every stage asked twice for its first item, and the retry prompt carried the problems
        for stage in ("bible", "outline", "scenes", "shots"):
            self.assertGreaterEqual(client.calls.count(stage), 2, stage)
        retries = [p for p in client.prompts if "rejected" in p]
        self.assertEqual(len(retries), 4)
        self.assertTrue(any("size must be one of" in p for p in retries))

    def test_gives_up_after_retries(self):
        class Bad(CountingClient):
            def generate(self, *a):
                return {"nonsense": True}
        with self.assertRaises(LLMError):
            write_all(self.proj, Bad(), log=self.quiet)

    def test_resume_makes_no_calls(self):
        write_all(self.proj, MockClient(), log=self.quiet)
        client = CountingClient()
        write_all(self.proj, client, log=self.quiet)
        self.assertEqual(client.calls, [])

    def test_resume_after_partial(self):
        write_all(self.proj, MockClient(), stages=["bible", "outline", "sequences"], log=self.quiet)
        client = CountingClient()
        write_all(self.proj, client, log=self.quiet)
        self.assertEqual(set(client.calls), {"shots"})
        self.assertEqual(len(client.calls), len(self.proj.scenes()))

    def test_only_and_force(self):
        write_all(self.proj, MockClient(), log=self.quiet)
        scene = self.proj.scenes()[1]
        f = self.proj.p("scenes", f"{scene['id']}.json")
        data = json.loads(f.read_text())
        data["shots"][0]["action"] = "HAND EDITED"
        f.write_text(json.dumps(data))
        # --only without --force leaves the edited scene alone
        client = CountingClient()
        write_shots(self.proj, client, log=self.quiet, only=scene["id"])
        self.assertEqual(client.calls, [])
        self.assertIn("HAND EDITED", f.read_text())
        # --force --only regenerates just that scene
        other = self.proj.p("scenes", f"{self.proj.scenes()[0]['id']}.json")
        other_before = other.read_text()
        write_shots(self.proj, client, log=self.quiet, force=True, only=scene["id"])
        self.assertEqual(client.calls, ["shots"])
        self.assertNotIn("HAND EDITED", f.read_text())
        self.assertEqual(other.read_text(), other_before)


class MockContent(unittest.TestCase):
    def test_passes_all_validators(self):
        for minutes in (3, 30, 90):
            with self.subTest(minutes=minutes):
                tmp = Path(tempfile.mkdtemp())
                self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
                proj = make_project(tmp / "p", minutes=minutes)
                write_all(proj, MockClient(), log=lambda *a: None)
                bible = proj.bible
                check_bible(bible)
                check_outline(proj.outline, bible)
                for seq in proj.sequences():
                    check_scene_list(proj.load("sequences", f"{seq['id']}.json"), bible, seq)
                for scene in proj.scenes():
                    check_shot_list(proj.load("scenes", f"{scene['id']}.json"), bible, scene)
                total = sum(s["duration_s"] for s in proj.shots())
                self.assertAlmostEqual(total / 60, minutes, delta=minutes * 0.2 + 0.5)


@unittest.skipUnless(HAVE_MEDIA, "needs ffmpeg, ffprobe and Pillow")
class CliEndToEnd(unittest.TestCase):
    def run_cli(self, home, *args, ok=True, env=None):
        e = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
        e.update({"DIRECTOR_HOME": str(home), **(env or {})})
        r = subprocess.run([sys.executable, "-m", "director", *args], cwd=ROOT, env=e,
                           capture_output=True, text=True)
        if ok:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def test_full_pipeline(self):
        home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        r = self.run_cli(home, "new", "a fox finds a whale", "--minutes", "3", "--slug", "fox")
        self.assertIn("project.json", r.stdout)
        # small frames keep the test quick
        pj = home / "fox" / "project.json"
        meta = json.loads(pj.read_text())
        meta.update(fps=12, resolution=[320, 180])
        pj.write_text(json.dumps(meta))
        # refuses to overwrite
        again = self.run_cli(home, "new", "other", "--slug", "fox", ok=False)
        self.assertEqual(again.returncode, 1)
        self.assertNotIn("Traceback", again.stderr)
        # writing without a key or --mock is a plain error
        nokey = self.run_cli(home, "write", ok=False)
        self.assertEqual(nokey.returncode, 1)
        self.assertIn("ANTHROPIC_API_KEY", nokey.stderr)
        self.assertNotIn("Traceback", nokey.stderr)

        for cmd in (["write", "--mock"], ["script"], ["prompts"], ["storyboard"], ["animatic"], ["blender"],
                    ["assemble"], ["status"]):
            r = self.run_cli(home, *cmd)
            if cmd[0] == "status":
                self.assertIn("movie (preview", r.stdout)       # cards stand in for every shot
        p = home / "fox"
        for rel in ("bible.json", "outline.json", "out/screenplay.txt", "out/voice_lines.csv", "prompts/shots.jsonl",
                    "out/storyboard.html", "out/animatic.mp4", "blender/render_all.sh", "blender/common.py",
                    "out/fox.mp4"):
            self.assertTrue((p / rel).is_file(), rel)
        proj = Project(p)
        shots = proj.shots()
        self.assertTrue(list((p / "blender" / "shots").glob("*.py")))
        self.assertEqual(len(list((p / "blender" / "shots").glob("*.py"))), len(shots))
        planned = sum(s["duration_s"] for s in shots)
        for name in ("out/fox.mp4", "out/animatic.mp4"):
            out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                                  "default=nw=1:nk=1", str(p / name)], capture_output=True, text=True)
            self.assertAlmostEqual(float(out.stdout), planned, delta=0.5, msg=name)

    def test_errors_are_plain(self):
        home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        r = self.run_cli(home, "status", ok=False)           # no projects at all
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("Traceback", r.stderr)
        self.run_cli(home, "new", "idea", "--slug", "a")
        r = self.run_cli(home, "animatic", ok=False)         # project exists, nothing written yet
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("Traceback", r.stderr)
        self.assertTrue(r.stderr.strip())

    def test_make_mock(self):
        home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        r = self.run_cli(home, "make", "a tiny robot", "--minutes", "1", "--mock", "--slug", "bot")
        self.assertTrue((home / "bot" / "out" / "animatic.mp4").is_file())
        self.assertTrue((home / "bot" / "blender" / "render_all.sh").is_file())


if __name__ == "__main__":
    unittest.main()
