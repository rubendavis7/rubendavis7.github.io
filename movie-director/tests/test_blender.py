import ast
import json
import os
import py_compile
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from director.blender import write_blender_project
from director.mock import MockClient
from director.model import Project
from director.writer import write_all

BPY_PYTHON = os.environ.get("DIRECTOR_BPY_PYTHON")   # an interpreter that can `import bpy`
HAVE_BASH = bool(shutil.which("bash"))


def make_project(root: Path) -> Project:
    root.mkdir(parents=True, exist_ok=True)
    (root / "project.json").write_text(json.dumps({
        "slug": "t", "title": "T", "idea": "a fox sails to a lighthouse", "minutes": 1,
        "audience": "family", "style": "stylized 3D", "fps": 12, "resolution": [1280, 720]}))
    proj = Project(root)
    write_all(proj, MockClient(), log=lambda *a: None)
    return proj


class BlenderProjectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.proj = make_project(Path(cls.tmp.name) / "proj")
        cls.root = write_blender_project(cls.proj, quality="draft", log=lambda *a: None)
        cls.shots = cls.proj.shots()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_layout(self):
        for name in ("common.py", "render_all.sh", "README_blender.md"):
            self.assertTrue((self.root / name).is_file(), name)
        scripts = sorted(p.stem for p in (self.root / "shots").glob("*.py"))
        self.assertEqual(scripts, sorted(s["id"] for s in self.shots))
        self.assertGreater(len(scripts), 5)

    def test_every_script_compiles(self):
        py_compile.compile(str(self.root / "common.py"), doraise=True, cfile=os.path.join(tempfile.gettempdir(), 'director_test.pyc'))
        for p in (self.root / "shots").glob("*.py"):
            py_compile.compile(str(p), doraise=True, cfile=os.path.join(tempfile.gettempdir(), 'director_test.pyc'))

    def test_embedded_data_matches_shot(self):
        """Each script carries its shot's data and only the characters/location it needs."""
        for shot in self.shots[:10]:
            tree = ast.parse((self.root / "shots" / f"{shot['id']}.py").read_text())
            data = {}
            for node in tree.body:
                if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and getattr(node.value.func, 'attr', '') == 'loads':
                    data[node.targets[0].id] = json.loads(ast.literal_eval(node.value.args[0]))
            self.assertEqual(data["SHOT"]["id"], shot["id"])
            self.assertEqual(data["SHOT"]["size"], shot["size"])
            self.assertEqual([c["id"] for c in data["CHARACTERS"]], shot["characters_in_frame"])
            for c in data["CHARACTERS"]:
                self.assertTrue({"id", "name", "color", "height_m"} <= set(c))
            self.assertIn("ground_color", data["LOCATION"])
            self.assertEqual(data["PROJECT"]["fps"], 12.0)

    def test_quotes_in_story_text_survive(self):
        """Apostrophes and triple quotes in the shot text must not break the generated script."""
        with tempfile.TemporaryDirectory() as t:
            proj = make_project(Path(t) / "p")
            sid = proj.scenes()[0]["id"]
            data = proj.load("scenes", f"{sid}.json")
            data["shots"][0]["action"] = "It's a '''tricky''' \"line\" \\ end"
            proj.save(data, "scenes", f"{sid}.json")
            root = write_blender_project(proj, log=lambda *a: None)
            py_compile.compile(str(root / "shots" / f"{data['shots'][0]['id']}.py"), doraise=True, cfile=os.path.join(tempfile.gettempdir(), 'director_test.pyc'))

    @unittest.skipUnless(HAVE_BASH, "bash not installed")
    def test_render_all_syntax_and_resume(self):
        sh = self.root / "render_all.sh"
        subprocess.run(["bash", "-n", str(sh)], check=True)
        text = sh.read_text()
        self.assertIn("set -u", text)
        self.assertIn('BLENDER="${BLENDER:-blender}"', text)
        # A fake Blender that "renders" 400 frames proves the loop, quoting and skip logic.
        fake = Path(self.tmp.name) / "fake blender"      # a space in the path tests quoting
        fake.write_text('#!/usr/bin/env bash\nout=""; while [ $# -gt 0 ]; do [ "$1" = "--out" ] && out="$2"; [ "$1" = "--quality" ] && q="$2"; '
                        '[ "$1" = "-P" ] && s="$2"; shift; done\nid="$(basename "$s" .py)"\nmkdir -p "$out/$id"\n'
                        'for i in $(seq 1 400); do : > "$out/$id/$(printf \'f_%04d.png\' "$i")"; done\n'
                        'printf "$q" > "$out/$id/.quality"\n')
        fake.chmod(0o755)
        out = Path(self.tmp.name) / "out dir"
        env = {**os.environ, "BLENDER": str(fake)}
        first = subprocess.run(["bash", str(sh), "-o", str(out)], env=env, capture_output=True, text=True)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn(f"rendered {len(self.shots)}, skipped 0, failed 0", first.stdout)
        second = subprocess.run(["bash", str(sh), "-o", str(out)], env=env, capture_output=True, text=True)
        self.assertIn(f"rendered 0, skipped {len(self.shots)}, failed 0", second.stdout)
        final = subprocess.run(["bash", str(sh), "-q", "final", "-o", str(out)], env=env, capture_output=True, text=True)
        self.assertIn(f"rendered {len(self.shots)}, skipped 0, failed 0", final.stdout)    # draft frames are not final
        typo = subprocess.run(["bash", str(sh), "-o", str(out), "s99_c99_999"], env=env, capture_output=True, text=True)
        self.assertEqual(typo.returncode, 2)
        self.assertIn("unknown shot id", typo.stderr)
        one = subprocess.run(["bash", str(sh), "-o", str(out), self.shots[0]["id"]], env=env, capture_output=True, text=True)
        self.assertIn("of 1)", one.stdout)
        missing = subprocess.run(["bash", str(sh)], env={**os.environ, "BLENDER": "/no/such/blender"}, capture_output=True, text=True)
        self.assertEqual(missing.returncode, 2)
        self.assertIn("Cannot find Blender", missing.stderr)


@unittest.skipUnless(BPY_PYTHON and Path(BPY_PYTHON).exists(), "set DIRECTOR_BPY_PYTHON to an interpreter with bpy")
class RealRenderTests(unittest.TestCase):
    def test_one_frame_render(self):
        with tempfile.TemporaryDirectory() as t:
            proj = make_project(Path(t) / "proj")
            root = write_blender_project(proj, log=lambda *a: None)
            shot = proj.shots()[1]
            out = Path(t) / "renders"
            cmd = [BPY_PYTHON, str(root / "shots" / f"{shot['id']}.py"), "--out", str(out), "--frames", "1", "--res-scale", "0.2"]
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
            self.assertEqual(r.returncode, 0, r.stdout[-1500:] + r.stderr[-1500:])
            png = out / shot["id"] / "f_0001.png"
            self.assertTrue(png.is_file())
            self.assertEqual(png.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
            try:
                from PIL import Image, ImageStat
            except ImportError:
                return
            im = Image.open(png).convert("RGB")
            self.assertEqual(im.size, (192, 108))
            self.assertGreater(max(ImageStat.Stat(im).stddev), 8, "image looks blank")
            # resumable: a second run must skip
            r2 = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
            self.assertEqual(r2.returncode, 0)
            self.assertIn("skipping", r2.stdout)

    def test_mixed_height_group_keeps_every_head_in_frame(self):
        """A 0.3 m and a 3.2 m character in a CLOSE/MEDIUM shot: both heads must project inside the frame."""
        probe = (
            "import sys, json\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "import bpy, common\n"
            "from bpy_extras.object_utils import world_to_camera_view\n"
            "out = {}\n"
            "for size in ('MEDIUM', 'MEDIUM_CLOSE', 'CLOSE'):\n"
            "    bpy.ops.wm.read_factory_settings(use_empty=True)\n"
            "    shot = {'id': 'x', 'size': size, 'angle': 'EYE', 'lens_mm': 35, 'movement': 'STATIC', 'duration_s': 1,\n"
            "            'lighting': 'DAY', 'characters_in_frame': ['a', 'b']}\n"
            "    chars = [{'id': 'a', 'name': 'A', 'color': '#ff0000', 'height_m': 0.3},\n"
            "             {'id': 'b', 'name': 'B', 'color': '#0000ff', 'height_m': 3.2}]\n"
            "    common.build_shot(shot, chars, {}, None, 12)\n"
            "    sc = bpy.context.scene; sc.frame_set(1)\n"
            "    heads = [o for o in bpy.data.objects if o.name.startswith('head')]\n"
            "    out[size] = sorted(round(world_to_camera_view(sc, sc.camera, o.matrix_world.translation).y, 2) for o in heads)\n"
            "print('RESULT' + json.dumps(out))\n")
        with tempfile.TemporaryDirectory() as t:
            proj = make_project(Path(t) / "proj")
            root = write_blender_project(proj, log=lambda *a: None)
            r = subprocess.run([BPY_PYTHON, "-c", probe, str(root)], capture_output=True, text=True, timeout=300)
            self.assertEqual(r.returncode, 0, r.stdout[-1500:] + r.stderr[-1500:])
            result = json.loads(r.stdout.split("RESULT")[1])
            for size, ys in result.items():
                self.assertEqual(len(ys), 2, size)
                for y in ys:
                    self.assertTrue(0.0 < y < 1.0, f"{size}: head at y={y} is outside the frame ({ys})")

    def test_quality_change_rerenders(self):
        """Draft frames must not be reused for a final render (the shot script tracks the quality)."""
        with tempfile.TemporaryDirectory() as t:
            proj = make_project(Path(t) / "proj")
            root = write_blender_project(proj, log=lambda *a: None)
            shot = proj.shots()[1]
            out = Path(t) / "renders"
            base = [BPY_PYTHON, str(root / "shots" / f"{shot['id']}.py"), "--out", str(out)]
            frames = out / shot["id"]
            frames.mkdir(parents=True)
            n = max(1, round(shot["duration_s"] * 12))
            for i in range(1, n + 1):                       # pretend a finished draft render exists
                (frames / f"f_{i:04d}.png").write_bytes(b"draft")
            (frames / ".quality").write_text("draft")
            r = subprocess.run(base + ["--quality", "draft"], capture_output=True, text=True, timeout=300)
            self.assertIn("skipping", r.stdout)
            r = subprocess.run(base + ["--quality", "final", "--frames", "1", "--res-scale", "0.1"],
                               capture_output=True, text=True, timeout=300)
            self.assertIn("skipping", r.stdout)             # test options never invalidate real frames
            # A real final render clears the draft frames first.  The shot is made invalid so it stops
            # right after that step instead of rendering a whole shot.
            script = root / "shots" / f"{shot['id']}.py"
            script.write_text(script.read_text().replace('"size": "', '"size": "NOPE_', 1))
            r = subprocess.run(base[:1] + [str(script)] + base[2:] + ["--quality", "final"],
                               capture_output=True, text=True, timeout=300)
            self.assertNotIn("skipping", r.stdout)
            self.assertEqual(list(frames.glob("f_*.png")), [])
            self.assertEqual((frames / ".quality").read_text(), "final")

    def test_bad_input_exits_nonzero(self):
        with tempfile.TemporaryDirectory() as t:
            proj = make_project(Path(t) / "proj")
            root = write_blender_project(proj, log=lambda *a: None)
            script = root / "shots" / f"{proj.shots()[0]['id']}.py"
            script.write_text(script.read_text().replace('"size": "', '"size": "NOPE_', 1))
            r = subprocess.run([BPY_PYTHON, str(script), "--out", str(Path(t) / "r"), "--frames", "1"],
                               capture_output=True, text=True, timeout=120)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("unknown shot size", r.stderr)


if __name__ == "__main__":
    unittest.main()
