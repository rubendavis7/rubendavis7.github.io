import csv
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from director import script_out, storyboard
from director.mock import MockClient
from director.model import Project
from director.writer import write_all

try:
    import PIL  # noqa: F401
    HAVE_PIL = True
except ImportError:
    HAVE_PIL = False
HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def make_project(root, minutes=1):
    (root / "project.json").write_text(json.dumps({
        "slug": "t", "title": "T", "idea": "a fox & <script>alert(1)</script>", "minutes": minutes,
        "audience": "family", "style": "stylized 3D", "fps": 12, "resolution": [320, 180]}))
    proj = Project(root)
    write_all(proj, MockClient(), log=lambda *a: None)
    return proj


class StoryboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.proj = make_project(cls.tmp)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_layout_scale_grows_with_size(self):
        bible = self.proj.bible
        cid = bible["characters"][0]["id"]
        scales = []
        for size in ("EXTREME_WIDE", "WIDE", "MEDIUM", "CLOSE", "EXTREME_CLOSE"):
            figs = storyboard.layout_figures({"size": size, "angle": "EYE", "characters_in_frame": [cid]}, bible)
            self.assertEqual(len(figs), 1)
            self.assertEqual(set(figs[0]), {"x", "y", "scale", "color", "name"})
            scales.append(figs[0]["scale"])
        self.assertEqual(scales, sorted(scales))

    def test_layout_spreads_characters(self):
        bible = self.proj.bible
        ids = [c["id"] for c in bible["characters"][:3]]
        figs = storyboard.layout_figures({"size": "WIDE", "angle": "EYE", "characters_in_frame": ids}, bible)
        self.assertEqual(len({f["x"] for f in figs}), 3)
        self.assertEqual(storyboard.layout_figures({"size": "WIDE", "characters_in_frame": []}, bible), [])

    def test_screenplay_voice_prompts(self):
        text = script_out.write_screenplay(self.proj).read_text()
        self.assertIn(" - DAY", text)
        self.assertRegex(text, r"(INT|EXT)\. [A-Z ]+ - [A-Z ]+")
        with script_out.write_voice_lines(self.proj).open() as fh:
            rows = list(csv.DictReader(fh))
        n = sum(len(s["dialogue"]) for s in self.proj.shots())
        self.assertEqual(len(rows), n)
        self.assertGreater(n, 0)
        lines = [json.loads(x) for x in script_out.write_shot_prompts(self.proj).read_text().splitlines()]
        self.assertEqual(len(lines), len(self.proj.shots()))
        self.assertIn("oversized head", lines[0]["prompt"])

    def test_html_escapes_everything(self):
        shot_path = next(self.proj.p("scenes").glob("*.json"))
        data = json.loads(shot_path.read_text())
        data["shots"][0]["action"] = "<script>alert(1)</script> & \"quotes\""
        shot_path.write_text(json.dumps(data))
        page = storyboard.write_storyboard_html(self.proj).read_text()
        self.assertNotIn("<script>", page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
        self.assertNotIn("http://", page.replace("http://www.w3.org", ""))

    @unittest.skipUnless(HAVE_PIL, "Pillow missing")
    def test_render_card(self):
        from PIL import Image
        shot = self.proj.shots()[0]
        shot = {**shot, "action": "word " * 400, "scene_title": "Long " * 60}
        f = self.tmp / "card.png"
        storyboard.render_card(self.proj, shot, f, (640, 360))
        with Image.open(f) as im:
            self.assertEqual(im.size, (640, 360))

    @unittest.skipUnless(HAVE_PIL and HAVE_FFMPEG, "Pillow or ffmpeg missing")
    def test_animatic_duration_and_cleanup(self):
        out = storyboard.write_animatic(self.proj, log=lambda *a: None)
        dur = float(subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(out)]))
        expected = sum(s["duration_s"] for s in self.proj.shots())
        self.assertAlmostEqual(dur, expected, delta=0.2)
        self.assertEqual([p.name for p in out.parent.iterdir() if p.is_dir()], [])
        streams = subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name", "-of", "csv=p=0", str(out)]).split()
        self.assertEqual(sorted(streams), [b"aac", b"h264"])


if __name__ == "__main__":
    unittest.main()
