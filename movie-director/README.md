# Director

Give it a movie idea. It plans the whole film and sets up the 3D animation for you.

It writes the story, the scenes and a shot list. It draws a storyboard, builds a rough
timed video (an "animatic"), and writes Blender scripts that render every shot in a
stylized, big-studio family-animation look: expressive characters, saturated color,
soft light, shallow depth of field, motion blur.

## What it can and cannot do

It can:

- Turn an idea into a story bible, outline, scenes and a shot list, up to feature length.
- Make a screenplay, a voice-line list, a storyboard page and an animatic video.
- Write a Blender script for every shot, and join the rendered shots into one movie.

It cannot:

- Make a finished Hollywood movie from one prompt. It plans and directs. Blender renders.
- Render for you. Rendering needs Blender and a decent computer, or a rented GPU machine.
- Give you polished characters. Out of the box they are simple placeholder figures.
  Swap in real rigged models (see below).
- Make voices or music. You add those as audio files.

Honest status: the planning, storyboard, animatic and assembly steps are tested end to end.
Rendering was tested with the Blender Python module, not the full Blender app, and not on a GPU.

## What you need

- Python 3.10 or newer.
- `pip install -r requirements.txt` (just Pillow).
- ffmpeg on your PATH (animatic and assembly).
- Blender 4.2 or newer, only when you render.
- For real stories: an Anthropic API key.

## 5-minute quickstart (no API key)

`--mock` writes obvious placeholder content, so you can see how everything fits together.

```
./director.sh new "a lighthouse keeper's cat rescues a lost whale" --minutes 3 --slug whale
./director.sh write --mock
./director.sh script
./director.sh storyboard
./director.sh animatic
./director.sh blender
./director.sh assemble
./director.sh status
```

Or all at once: `./director.sh make "your idea" --minutes 3 --mock`

The launcher is `director.sh` (the folder `director` is the Python code). If you prefer,
run `python3 -m director ...` instead. Every command prints the files it made.
Open `out/storyboard.html` in a browser and `out/whale.mp4` in a video player.

## Real use

```
export ANTHROPIC_API_KEY=your-key-here
./director.sh new "your idea, in a sentence or two" --minutes 90 --audience family
./director.sh write
```

Options for `new`: `--title` (leave it off and the model invents one), `--minutes` (default 90, up to 600), `--audience`, `--style`, `--slug`.
Options for `write`: `--stage bible|outline|sequences|shots|all`, `--only`, `--force`,
`--model`, `--max-tokens`. `write` can be stopped and run again: it picks up where it left off.
Bad answers from the model are sent back to it, together with the answer and a list of what was wrong.
`--only` never redoes the bible or outline, and a mistyped id is an error. Forcing the bible, outline or a
sequence moves the work that no longer matches into `previous/<time>/` instead of reusing it.
A damaged (empty or half-written) file is named by `status` and redone by the next `write`.

Then render. `./director.sh blender` writes a `blender/` folder. Run
`blender/render_all.sh` (set `BLENDER=/path/to/blender` if it is not on your PATH). It skips
shots that are already rendered, so you can stop and restart it. Use
`./director.sh blender --quality final` for full resolution.
Then `./director.sh assemble`. Shots not yet rendered show their storyboard card, so you can
preview the whole film at any time. `--fallback skip` leaves them out. `--strict` fails
instead.

## Folder layout

Projects live in `projects/` next to the tool, or wherever `DIRECTOR_HOME` points.
Choose one with `-p name` (not needed if you only have one).

```
projects/whale/
  project.json        your idea, length, style, frame rate, resolution
  bible.json          characters, locations, look
  outline.json        the movie as sequences
  sequences/s01.json  scenes of each sequence
  scenes/s01_c01.json the shot list of each scene
  continuity.json     short recaps used to keep the story consistent
  out/                screenplay.txt, voice_lines.csv, storyboard.html, animatic.mp4, whale.mp4
  prompts/shots.jsonl one text prompt per shot, for image or video tools
  blender/            render scripts, render_all.sh
  renders/            rendered frames, one folder per shot
  audio/              your voice and music files (optional)
  assets/characters/  your Blender character models (optional)
```

## Editing by hand

Every file is plain JSON. Open it in any text editor, change it, save, and run the later steps again.
For example, edit a shot in `scenes/s01_c02.json`, then run `script`, `storyboard`, `animatic`,
`blender`. Keep the allowed words for size, angle, movement and lighting (they are listed in
`director/model.py`).

## Regenerate one scene

```
./director.sh write --stage shots --only s03_c02 --force     # one scene
./director.sh write --stage sequences --only s03 --force     # replan a sequence's scenes
```

Replanning a sequence moves its old shot lists to `previous/`; write the new ones with
`--stage shots --only s03`. Frames are rendered per quality: asking for `--quality final` after a draft
pass re-renders the shots (draft frames are replaced, not reused). A shot whose frame folder is
incomplete (an interrupted render) is reported by `assemble` and `status`, and a storyboard card stands in.

## Real characters

Put a Blender file at `assets/characters/<character id>.blend` (ids are in `bible.json`).
Inside it, have a collection or object with that same id. The character should stand on the
ground at the origin, facing -Y. It is scaled to `height_m` from the bible. Then run
`./director.sh blender` again. Characters without a file stay placeholders.

## Voice and music

- Voice: put `audio/<shot_id>.wav` (or mp3, m4a, ogg) per shot. `out/voice_lines.csv` lists every line.
- Music: `audio/music.mp3` (or wav, m4a, ogg). It is mixed quietly under the whole film.

Run `animatic` or `assemble` again to hear them.

## Long movies

Work one sequence at a time. Write the bible and outline first (`--stage bible`, then `--stage outline`)
and read them. Fix them by hand. Then do `--stage sequences`, then shots, a sequence at a time
with `--only s01`. A 90-minute film is hundreds of shots, so render a few sequences first to
check the look. The 80-minute animatic took about 7 minutes to encode in testing.

## Copyright

Make original characters and stories. The tool tells the model not to use characters or
worlds from existing films, but you are responsible for what you make and release. Do not
paste other studios' characters into your idea or your model files.

## Privacy

This folder sits inside a public GitHub Pages repository. Do not commit your projects here:
your ideas and renders would be published. Set `DIRECTOR_HOME` to a folder outside the repo,
or keep `projects/` out of git.

## Tests

`python3 -m unittest discover -s tests -v`. To include the real Blender-module tests, set
`DIRECTOR_BPY_PYTHON` to a Python that has `bpy` installed.
