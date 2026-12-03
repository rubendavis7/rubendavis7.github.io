"""Prompts for each writing stage.  The model must answer with one JSON object."""

from __future__ import annotations

import json

from .model import ANGLES, LIGHTING, MOVES, SIZES

SYSTEM = """You are a feature-animation story team: screenwriter, story artist and director in one.
Reply with ONE JSON object and nothing else: no markdown fences, no commentary.

Rules:
- Everything is ORIGINAL. Never use characters, names, places, jokes or plot from any existing film,
  show, game or franchise, even if the idea resembles one. Invent your own.
- Write for the audience given. Comedy needs specific, visual, character-driven gags, not generic ones.
- Characters are designed for 3D animation: distinct silhouettes, strong shape language, clear voices.
- Use ids exactly as given in the bible: lowercase letters, digits and hyphens.
- Be concrete. Say what the camera sees and what each character does. No filler."""


def _compact_bible(bible: dict) -> str:
    chars = [{k: c[k] for k in ("id", "name", "species", "role", "look", "personality", "voice")} for c in bible["characters"]]
    locs = [{k: x[k] for k in ("id", "name", "description", "setting")} for x in bible["locations"]]
    return json.dumps({"title": bible["title"], "logline": bible["logline"], "tone": bible.get("tone", ""),
                       "style": bible["style"], "characters": chars, "locations": locs}, ensure_ascii=False)


def bible_prompt(ctx: dict) -> str:
    return f"""Create the story bible for an animated feature.

IDEA: {ctx['idea']}
AUDIENCE: {ctx.get('audience', 'family')}
RUNTIME: about {ctx['minutes']} minutes
VISUAL STYLE TO TARGET: {ctx.get('style') or 'stylized 3D feature animation, expressive and saturated'}
{('TITLE (keep it): ' + ctx['title']) if ctx.get('title') else 'Invent a title.'}

Return JSON:
{{"title": "", "logline": "", "genre": "", "tone": "", "themes": ["", ""],
 "style": {{"look": "one paragraph on the look of the film", "palette": ["#rrggbb", "..."], "camera_language": "how the camera behaves in this movie"}},
 "characters": [{{"id": "", "name": "", "species": "", "role": "hero|sidekick|rival|mentor|villain|...", "look": "design in one or two sentences: shape, colors, costume, signature feature",
   "personality": "", "voice": "how they sound and talk", "arc": "how they change", "color": "#rrggbb main body color", "height_m": 1.6}}],
 "locations": [{{"id": "", "name": "", "description": "what the camera sees", "setting": "INT|EXT", "ground_color": "#rrggbb"}}]}}

Give 5 to 8 characters (a movie this long needs a real cast) and 6 to 10 locations."""


def outline_prompt(ctx: dict) -> str:
    return f"""Break this movie into {ctx['n_sequences']} sequences that total about {ctx['minutes']} minutes.
A sequence is a continuous chunk of story of several scenes (3 to 8 minutes) with its own mini arc.
Use a clear three-act structure with a strong midpoint, an all-is-lost moment and a satisfying finish.

BIBLE: {_compact_bible(ctx['bible'])}

Return JSON:
{{"sequences": [{{"act": 1, "title": "", "summary": "3 to 5 sentences of what happens", "minutes": 5.0,
 "character_ids": ["..."], "location_ids": ["..."], "ends_with": "the hook or turn into the next sequence"}}]}}
Exactly {ctx['n_sequences']} sequences, in story order. Sequence minutes must add up to about {ctx['minutes']}."""


def scenes_prompt(ctx: dict) -> str:
    seq = ctx["sequence"]
    prev = ctx.get("previous") or []
    return f"""Plan the scenes of one sequence.

BIBLE: {_compact_bible(ctx['bible'])}
WHOLE MOVIE: {json.dumps([{k: s[k] for k in ('id', 'title', 'summary')} for s in ctx['outline']['sequences']], ensure_ascii=False)}
THIS SEQUENCE: {json.dumps(seq, ensure_ascii=False)}
STORY SO FAR (last scenes): {json.dumps(prev, ensure_ascii=False)}

Return JSON:
{{"scenes": [{{"title": "", "location_id": "", "lighting": "one of {LIGHTING}",
 "character_ids": ["..."], "purpose": "why this scene exists", "beats": ["what happens, in order, one line each"], "minutes": 1.0}}]}}
Write 2 to 5 scenes whose minutes add up to about {seq['minutes']}. Scenes must pay off the sequence summary and end on '{seq.get('ends_with', '')}'."""


def shots_prompt(ctx: dict) -> str:
    scene = ctx["scene"]
    secs = round(scene["minutes"] * 60)
    return f"""Write the shot list for one scene, as a director would cover it.

BIBLE: {_compact_bible(ctx['bible'])}
SCENE: {json.dumps(scene, ensure_ascii=False)}
STORY SO FAR (last scenes): {json.dumps(ctx.get('previous') or [], ensure_ascii=False)}

Return JSON:
{{"summary": "2 sentence recap of what happened in this scene, for continuity",
 "shots": [{{"size": "one of {SIZES}", "angle": "one of {ANGLES}", "lens_mm": 35,
  "movement": "one of {MOVES}", "duration_s": 4.0,
  "characters_in_frame": ["ids"], "action": "what the camera sees and what happens, concrete and visual",
  "dialogue": [{{"character": "id", "line": "spoken line"}}],
  "lighting": "one of {LIGHTING}", "sfx": "", "music": ""}}]}}

The shots must total about {secs} seconds (average 3 to 5 seconds; fast comedy cuts shorter, emotional beats longer).
Vary shot size so the scene breathes: establish with a wide, cover action in mediums, land emotion in closes.
Keep dialogue short and funny or true. A narrator may speak with the character id "narrator". Every beat of the scene must appear on screen."""
