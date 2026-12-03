"""Offline stand-in for the model.  Everything it writes is marked [MOCK] so nobody mistakes it
for a real story.  It exists to test and demo the pipeline: shot lists, storyboard, animatic,
Blender scripts and assembly all work on this content."""

from __future__ import annotations

import hashlib
import random

from .model import ANGLES, LIGHTING, MOVES, SIZES, slugify

ANIMALS = ["fox", "hippo", "penguin", "lemur", "giraffe", "zebra", "otter", "toucan", "tortoise", "badger"]
NAMES = ["Biscuit", "Marlo", "Pepper", "Juniper", "Tuck", "Wilbur", "Dot", "Gus", "Nova", "Clementine", "Rocco", "Tilly"]
PLACES = [("Sunny Harbor", "EXT", "#78b6c9"), ("The Old Lighthouse", "EXT", "#9a8f7a"), ("Mango Market", "EXT", "#c9a24b"),
          ("Cargo Hold", "INT", "#7a6a58"), ("Treetop Village", "EXT", "#5a9a4a"), ("Grand Ballroom", "INT", "#a07a6a"),
          ("Salt Flats", "EXT", "#d8d0bc"), ("Rooftop Garden", "EXT", "#6fae4f")]
ROLES = ["hero", "sidekick", "rival", "mentor", "comic relief", "villain"]
COLORS = ["#d9822b", "#7a8fb5", "#e8c547", "#6bb38a", "#c76b8a", "#8c6bb3"]
STRUCTURE = ["Opening image and ordinary world", "Meet the crew", "The call to adventure", "Crossing the threshold",
             "New world, new rules", "Allies and enemies", "First big setback", "Midpoint twist", "Stakes rise",
             "The plan falls apart", "All is lost", "Dark night of the soul", "Regroup and a new plan",
             "Final push", "Climax", "Resolution and a new normal"]
SIZE_CYCLE = ["WIDE", "MEDIUM", "CLOSE", "OVER_SHOULDER", "MEDIUM", "FULL", "CLOSE", "MEDIUM_CLOSE"]
MOVE_CYCLE = ["PUSH_IN", "STATIC", "PAN_RIGHT", "STATIC", "TRACK_LEFT", "PULL_OUT", "STATIC", "ORBIT", "CRANE_UP", "HANDHELD"]


class MockClient:
    name = "mock"

    def generate(self, stage: str, system: str, prompt: str, context: dict) -> dict:
        return getattr(self, f"_{stage}")(context)

    # -- stages
    def _bible(self, c):
        rng = random.Random(int(hashlib.sha256(c["idea"].encode()).hexdigest(), 16))
        names = rng.sample(NAMES, 6)
        species = rng.sample(ANIMALS, 6)
        chars = [{
            "id": slugify(n), "name": n, "species": sp, "role": ROLES[i],
            "look": f"[MOCK] A {sp} with an oversized head, a bright scarf and one signature mannerism.",
            "personality": "[MOCK] placeholder personality", "voice": "[MOCK] placeholder voice",
            "arc": "[MOCK] learns something", "color": COLORS[i], "height_m": round(rng.uniform(0.6, 2.2), 2),
        } for i, (n, sp) in enumerate(zip(names, species))]
        places = rng.sample(PLACES, 5)
        locs = [{"id": slugify(n), "name": n, "description": f"[MOCK] {n}, colorful and busy.",
                 "setting": s, "ground_color": g} for n, s, g in places]
        title = c.get("title") or "[MOCK] " + " ".join(c["idea"].split()[:5]).title()
        return {"title": title, "logline": f"[MOCK] {c['idea']}", "genre": "family comedy adventure",
                "tone": "warm, fast, funny", "themes": ["friendship", "courage"],
                "style": {"look": c.get("style") or "stylized 3D feature animation", "palette": COLORS[:4],
                          "camera_language": "wide establishing shots, fast comedic pushes, low heroic angles"},
                "characters": chars, "locations": locs}

    def _outline(self, c):
        n, total = c["n_sequences"], c["minutes"]
        bible = c["bible"]
        cids = [x["id"] for x in bible["characters"]]
        lids = [x["id"] for x in bible["locations"]]
        seqs = []
        for i in range(n):
            beat = STRUCTURE[min(len(STRUCTURE) - 1, i * len(STRUCTURE) // n)]
            seqs.append({"act": 1 if i < n / 4 else (3 if i >= n * 3 / 4 else 2),
                         "title": f"[MOCK] {beat}", "summary": f"[MOCK] {beat}: placeholder summary of this stretch of the story.",
                         "minutes": round(total / n, 2), "character_ids": cids[:3 + i % 3],
                         "location_ids": [lids[i % len(lids)], lids[(i + 1) % len(lids)]],
                         "ends_with": "[MOCK] a hook into the next sequence"})
        return {"sequences": seqs}

    def _scenes(self, c):
        seq, n = c["sequence"], 3
        scenes = []
        for k in range(n):
            scenes.append({"title": f"[MOCK] {seq['title'].replace('[MOCK] ', '')} / part {k + 1}",
                           "location_id": seq["location_ids"][k % len(seq["location_ids"])],
                           "lighting": LIGHTING[k % 3], "character_ids": seq["character_ids"],
                           "purpose": "[MOCK] move the story forward",
                           "beats": ["[MOCK] set up", "[MOCK] complication", "[MOCK] turn"],
                           "minutes": round(seq["minutes"] / n, 2)})
        return {"scenes": scenes}

    def _shots(self, c):
        scene = c["scene"]
        secs = scene["minutes"] * 60
        n = max(4, min(14, round(secs / 4)))
        dur = max(1.5, round(secs / n, 1))
        chars = scene["character_ids"] or [c["bible"]["characters"][0]["id"]]
        shots = []
        for i in range(n):
            speaker = chars[i % len(chars)]
            talks = i % 3 == 1
            shots.append({
                "size": SIZE_CYCLE[i % len(SIZE_CYCLE)], "angle": ANGLES[0 if i % 4 else 1],
                "lens_mm": [24, 35, 50, 85][i % 4], "movement": MOVE_CYCLE[i % len(MOVE_CYCLE)],
                "duration_s": dur, "characters_in_frame": chars[: 1 + (i % min(3, len(chars)))] if i else chars[:3],
                "action": f"[MOCK] Beat {i + 1}: {speaker} reacts in {scene['title'].replace('[MOCK] ', '')}.",
                "dialogue": [{"character": speaker, "line": "[MOCK] Placeholder line."}] if talks else [],
                "lighting": scene.get("time_of_day", "DAY"), "sfx": "", "music": "",
            })
        return {"summary": f"[MOCK] Recap of {scene['title']}.", "shots": shots}
