"""Command line: `./director.sh new "idea"`, then write / script / storyboard / animatic / blender / assemble."""

from __future__ import annotations

import argparse
import datetime
import math
import os
import sys
from pathlib import Path

from . import model
from .llm import LLMError, make_client
from .model import Project, ValidationError

MAX_MINUTES = 600       # ten hours; anything bigger is a typo and would run for ages

DEFAULT_HOME = Path(__file__).resolve().parent.parent / "projects"

EPILOG = """\
typical workflow:
  ./director.sh new "a lighthouse keeper's cat rescues a lost whale" --minutes 90
  ./director.sh write --mock          # or set ANTHROPIC_API_KEY and drop --mock
  ./director.sh script                # screenplay + voice lines
  ./director.sh storyboard            # open out/storyboard.html in a browser
  ./director.sh animatic              # timed storyboard video, to judge pacing
  ./director.sh blender               # Blender render scripts (then run blender/render_all.sh)
  ./director.sh assemble              # final movie (cards stand in for unrendered shots)
  ./director.sh status                # what is done, what is next
or do it all at once:  ./director.sh make "idea" ... (see: ./director.sh make -h)

Projects live in $DIRECTOR_HOME (default: the 'projects' folder next to this tool).
"""


class Expected(Exception):
    """A failure the user can understand and fix; printed as one line."""


def home() -> Path:
    return Path(os.environ.get("DIRECTOR_HOME") or DEFAULT_HOME)


def get_project(args) -> Project:
    try:
        proj = model.find_project(home(), args.project)
    except SystemExit as e:                     # find_project reports problems via SystemExit(message)
        raise Expected(str(e)) from None
    if not proj.exists:
        raise Expected(f"No project at {proj.path}. Start one with: ./director.sh new \"your idea\"")
    return proj


def produced(path) -> None:
    print(f"  -> {path}")


# ----------------------------------------------------------------------------- commands
def cmd_new(args) -> Project:
    idea = " ".join(args.idea).strip()
    if not idea:
        raise Expected("Give your movie idea, e.g.: ./director.sh new \"a shy robot learns to dance\"")
    if not math.isfinite(args.minutes) or not 0 < args.minutes <= MAX_MINUTES:
        raise Expected(f"--minutes must be a number between 0 and {MAX_MINUTES:g}, not {args.minutes}")
    slug = model.slugify(args.slug or "", "") or model.slugify(args.title or "", "") or model.slugify(idea, "movie")

    def taken(name):
        path = home() / name
        return (path / "project.json").exists() or path.exists() and any(path.iterdir())

    if taken(slug) and args.slug:
        raise Expected(f"A project named '{slug}' already exists at {home() / slug}. Pick another --slug.")
    base, n = slug, 1
    while taken(slug):                  # derived names (titles in other scripts all become 'movie') get -2, -3, ...
        n += 1
        slug = f"{base}-{n}"
    path = home() / slug
    proj = Project(path)
    proj.save({
        "slug": slug, "title": (args.title or "").strip(), "idea": idea, "minutes": args.minutes,
        "audience": args.audience, "style": args.style or model.DEFAULT_STYLE, "fps": 24,
        "resolution": [1920, 1080], "created": datetime.date.today().isoformat(),
    }, "project.json")
    print(f"Created project '{slug}'")
    produced(path / "project.json")
    print(f"Next: ./director.sh -p {slug} write --mock   (or set ANTHROPIC_API_KEY and leave off --mock)")
    return proj


def cmd_write(args, proj=None) -> None:
    from . import writer
    proj = proj or get_project(args)
    client = make_client(args.mock, args.model, args.max_tokens)
    stages = writer.STAGES if args.stage == "all" else [args.stage]
    if args.only and not {"sequences", "shots"} & set(stages):
        raise Expected("--only works with the sequences and shots stages")
    writer.write_all(proj, client, stages=stages, log=print, force=args.force, only=args.only)
    for rel in ("bible.json", "outline.json"):
        if proj.has(rel):
            produced(proj.p(rel))
    produced(proj.p("sequences"))
    produced(proj.p("scenes"))


def cmd_script(args, proj=None) -> None:
    from . import script_out
    proj = proj or get_project(args)
    produced(script_out.write_screenplay(proj))
    produced(script_out.write_voice_lines(proj))


def cmd_prompts(args, proj=None) -> None:
    from . import script_out
    produced(script_out.write_shot_prompts(proj or get_project(args)))


def cmd_storyboard(args, proj=None) -> None:
    from . import storyboard
    produced(storyboard.write_storyboard_html(proj or get_project(args)))


def cmd_animatic(args, proj=None) -> None:
    from . import storyboard
    produced(storyboard.write_animatic(proj or get_project(args), log=print))


def cmd_blender(args, proj=None) -> None:
    from . import blender
    root = blender.write_blender_project(proj or get_project(args), quality=args.quality, log=print)
    produced(root / "render_all.sh")
    produced(root / "README_blender.md")


def cmd_assemble(args, proj=None) -> None:
    from . import assemble
    produced(assemble.assemble(proj or get_project(args), fallback=args.fallback, strict=args.strict, log=print))


def cmd_status(args, proj=None) -> None:
    from . import assemble
    print(assemble.format_status(assemble.status(proj or get_project(args))))


def cmd_make(args) -> None:
    """Create the project, then run every stage; stop at the first failure."""
    make_client(args.mock, args.model, args.max_tokens)      # no key? say so before creating a project to clean up
    proj = cmd_new(args)
    args.project = str(proj.path)
    args.stage, args.only, args.force = "all", None, False
    steps = [("write", cmd_write), ("script", cmd_script), ("prompts", cmd_prompts),
             ("storyboard", cmd_storyboard), ("animatic", cmd_animatic), ("blender", cmd_blender)]
    for name, fn in steps:
        print(f"== {name} ==")
        try:
            fn(args, proj)
        except Exception as e:
            _fail(e, prefix=f"Stopped at '{name}': ")
            mock = " --mock" if args.mock and name == "write" else ""
            raise Expected(f"Stopped at '{name}'. Fix that, then continue with the individual commands "
                           f"(./director.sh -p {proj.path.name} {name}{mock}, ...). Work so far is saved.") from None
    print("Done. Render with blender/render_all.sh, then: ./director.sh assemble")


# ----------------------------------------------------------------------------- parser
def _minutes(text: str) -> float:
    try:
        v = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{text}' is not a number") from None
    if not math.isfinite(v) or not 0 < v <= MAX_MINUTES:
        raise argparse.ArgumentTypeError(f"must be more than 0 and at most {MAX_MINUTES} (minutes), not {text}")
    return v


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="director", description="Plan and direct a stylized 3D animated movie from an idea.",
                                 epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-p", "--project", help="project slug or folder (optional if only one project exists)")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="command")

    def new_opts(p):
        p.add_argument("idea", nargs="+", help="your movie idea, in a sentence or two")
        p.add_argument("--title")
        p.add_argument("--minutes", type=_minutes, default=90, help=f"target running time (default 90, max {MAX_MINUTES})")
        p.add_argument("--audience", default="family")
        p.add_argument("--style", help="visual style sentence (default: stylized family 3D animation)")
        p.add_argument("--slug", help="folder name for the project")

    def write_opts(p):
        p.add_argument("--mock", action="store_true", help="use placeholder content, no API key needed")
        p.add_argument("--model")
        p.add_argument("--max-tokens", type=int, default=8000)

    p = sub.add_parser("new", help="create a project from an idea", epilog="example: director new \"a shy robot learns to dance\" --minutes 20")
    new_opts(p)
    p.set_defaults(fn=cmd_new)

    p = sub.add_parser("write", help="write bible, outline, scenes and shot lists (resumes where it stopped)")
    p.add_argument("--stage", choices=["bible", "outline", "sequences", "shots", "all"], default="all")
    p.add_argument("--only", help="only this sequence (s03) or scene (s03_c02)")
    p.add_argument("--force", action="store_true", help="redo even if already written")
    write_opts(p)
    p.set_defaults(fn=cmd_write)

    for name, fn, helptext in [("script", cmd_script, "screenplay.txt and voice_lines.csv"),
                               ("prompts", cmd_prompts, "shot prompts (shots.jsonl) for image/video tools"),
                               ("storyboard", cmd_storyboard, "HTML storyboard"),
                               ("animatic", cmd_animatic, "timed storyboard video (needs Pillow and ffmpeg)"),
                               ("status", cmd_status, "show progress and the next step")]:
        sub.add_parser(name, help=helptext).set_defaults(fn=fn)

    p = sub.add_parser("blender", help="write Blender render scripts")
    p.add_argument("--quality", choices=["draft", "final"], default="draft")
    p.set_defaults(fn=cmd_blender)

    p = sub.add_parser("assemble", help="join rendered shots, audio and music into the movie (needs ffmpeg)")
    p.add_argument("--fallback", choices=["animatic", "skip"], default="animatic",
                   help="what to use for shots not rendered yet (default: storyboard card)")
    p.add_argument("--strict", action="store_true", help="fail if any shot is not rendered")
    p.set_defaults(fn=cmd_assemble)

    p = sub.add_parser("make", help="new + write + script + prompts + storyboard + animatic + blender")
    new_opts(p)
    write_opts(p)
    p.add_argument("--quality", choices=["draft", "final"], default="draft")
    p.set_defaults(fn=cmd_make)
    return ap


def _fail(e: Exception, prefix: str = "") -> None:
    if isinstance(e, ValidationError):
        msg = "The data is not valid: " + "; ".join(e.problems[:5])
    elif isinstance(e, ImportError):
        msg = f"A required Python package is missing ({e.name or e}). Install it with: pip install -r requirements.txt"
    else:
        msg = str(e) or e.__class__.__name__
    print(f"{prefix}{' '.join(msg.split())[:600]}", file=sys.stderr)


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        args.fn(args)
    except Expected as e:
        print(str(e), file=sys.stderr)
        return 1
    except (LLMError, FileNotFoundError, ValidationError, ImportError, RuntimeError, ValueError, OSError) as e:
        _fail(e)
        return 1
    return 0
