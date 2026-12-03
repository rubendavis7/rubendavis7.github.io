import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from director import assemble as A
from director.mock import MockClient
from director.model import Project
from director.writer import write_all

try:
    import PIL  # noqa: F401
    HAVE_PIL = True
except ImportError:
    HAVE_PIL = False
HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
FPS = 12


def ff(*args):
    subprocess.run(["ffmpeg", "-y", "-v", "error", *map(str, args)], check=True)


def probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name,width,height,r_frame_rate:format=duration",
                        "-of", "json", str(path)], capture_output=True, text=True, check=True)
    d = json.loads(r.stdout)
    return float(d["format"]["duration"]), {s["codec_type"]: s for s in d["streams"]}


def make_project(root, minutes=1):
    root.mkdir(parents=True, exist_ok=True)
    (root / "project.json").write_text(json.dumps({
        "slug": "t", "title": "T", "idea": "a fox", "minutes": minutes, "audience": "family",
        "style": "stylized 3D", "fps": FPS, "resolution": [320, 180]}))
    proj = Project(root)
    write_all(proj, MockClient(), log=lambda *a: None)
    return proj


class StatusTests(unittest.TestCase):
    def test_empty_and_half_finished(self):
        with tempfile.TemporaryDirectory() as d:
            info = A.status(Project(Path(d)))
            self.assertFalse(info["has_project"])
            self.assertIn("Next step", A.format_status(info))
            (Path(d) / "project.json").write_text(json.dumps({"slug": "x", "title": "X", "minutes": 2}))
            info = A.status(Project(Path(d)))
            self.assertIn("bible", info["next_step"])
            (Path(d) / "bible.json").write_text("{not json")     # corrupt file must not crash
            A.format_status(A.status(Project(Path(d))))


@unittest.skipUnless(HAVE_FFMPEG and HAVE_PIL, "needs ffmpeg and Pillow")
class AssembleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.proj = make_project(cls.tmp / "p")
        cls.shots = cls.proj.shots()
        cls.total = sum(s["duration_s"] for s in cls.shots)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_1_cards_only(self):
        self.assertGreater(len(self.shots), 3)
        info = A.status(self.proj)
        self.assertEqual(info["shots_rendered"], 0)
        out = A.assemble(self.proj, log=lambda *a: None)
        dur, streams = probe(out)
        self.assertAlmostEqual(dur, self.total, delta=0.1)
        self.assertEqual(set(streams), {"video", "audio"})
        self.assertEqual((streams["video"]["width"], streams["video"]["height"]), (320, 180))
        self.assertFalse(list((self.proj.p("out")).glob("assemble_*")))      # temp files cleaned

    def test_2_real_media_audio_music_and_cache(self):
        p, s = self.proj, self.shots
        (p.p("renders")).mkdir(exist_ok=True)
        (p.p("audio")).mkdir(exist_ok=True)
        ff("-f", "lavfi", "-i", "testsrc=size=1000x562:rate=24:duration=30", "-pix_fmt", "yuv420p", p.p("renders", f"{s[0]['id']}.mp4"))
        seq = p.p("renders", s[1]["id"])
        seq.mkdir()
        ff("-f", "lavfi", "-i", "smptebars=size=640x480:rate=24", "-frames:v", str(round(s[1]["duration_s"] * FPS)), seq / "f_%04d.png")
        ff("-f", "lavfi", "-i", "sine=frequency=440:duration=1", p.p("audio", f"{s[0]['id']}.wav"))
        ff("-f", "lavfi", "-i", "sine=frequency=220:duration=3", p.p("audio", "music.mp3"))
        media = A.shot_media(p, s[0])
        self.assertEqual(media["kind"], "file")
        self.assertEqual(A.shot_media(p, s[1])["kind"], "frames")
        self.assertIsNone(A.shot_media(p, s[2])["video"])
        logs = []
        out = A.assemble(p, log=logs.append)
        dur, streams = probe(out)
        self.assertAlmostEqual(dur, self.total, delta=0.1)
        self.assertEqual(set(streams), {"video", "audio"})
        self.assertIn("2 real renders", logs[-1])
        self.assertIn("1 shots with audio", logs[-1])
        # second run: nothing changed, so clips are not re-encoded
        clip = p.p("out", "clips", f"{s[0]['id']}.mkv")
        mtimes = {f: f.stat().st_mtime_ns for f in p.p("out", "clips").glob("*.mkv")}
        A.assemble(p, log=lambda *a: None)
        self.assertEqual(mtimes, {f: f.stat().st_mtime_ns for f in p.p("out", "clips").glob("*.mkv")})
        self.assertTrue(clip.is_file())
        # changing one input re-encodes only that shot
        ff("-f", "lavfi", "-i", "sine=frequency=330:duration=2", p.p("audio", f"{s[2]['id']}.wav"))
        A.assemble(p, log=lambda *a: None)
        changed = [f.stem for f, t in mtimes.items() if f.stat().st_mtime_ns != t]
        self.assertEqual(changed, [s[2]["id"]])

    def test_3_skip_and_strict(self):
        with self.assertRaises(RuntimeError) as cm:
            A.assemble(self.proj, strict=True, log=lambda *a: None)
        self.assertIn(self.shots[2]["id"], str(cm.exception))
        self.assertIsNone(A.encode_shot(self.proj, self.shots[2], "skip"))
        out = A.assemble(self.proj, fallback="skip", log=lambda *a: None)
        kept = self.shots[:2]
        self.assertAlmostEqual(probe(out)[0], sum(x["duration_s"] for x in kept), delta=0.1)

    def test_4_encode_shot_exact_length(self):
        clip = A.encode_shot(self.proj, self.shots[0])
        try:
            self.assertAlmostEqual(probe(clip)[0], self.shots[0]["duration_s"], delta=1.5 / FPS)
        finally:
            shutil.rmtree(clip.parent, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
