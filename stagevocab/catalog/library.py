"""Synthetic exemplars, vocabulary, and durable clip identity."""

from contextlib import contextmanager
from dataclasses import dataclass
import json
import sqlite3

from stagevocab.motion import parse_clip


@dataclass(frozen=True)
class Word:
    id: str
    label: str
    family: str
    meaning: str
    cue: str

    def record(self):
        return vars(self).copy()


WORDS = {
    word.id: word for word in (
        Word("seed", "留籽", "展腕", "把种子留给下次排练", "主动作小幅向外，腕位保持较低"),
        Word("wing", "开翼", "展腕", "邀请同伴把道具展开", "主动作抬右腕，向外展开"),
        Word("gather", "合光", "合拢", "把两处照明想象成一束", "两腕向中央靠近后保持"),
        Word("shelter", "收伞", "合拢", "把一件虚构道具收起", "双腕靠近后左腕下落"),
        Word("marker", "立标", "单腕", "标记这一轮的起点", "左腕上抬，右腕基本静止"),
    )
}

# Wrist paths are specified at prep, stroke, and release keyframes. Coordinates
# use image axes. These are invented gestures and meanings.
KEYS = {
    "seed": ((40, 55, 60, 54), (40, 54, 63, 53), (39, 54, 73, 51), (41, 56, 63, 55)),
    "wing": ((40, 55, 60, 54), (40, 54, 64, 51), (38, 54, 80, 29), (41, 56, 63, 55)),
    "gather": ((30, 48, 70, 48), (34, 49, 66, 49), (46, 46, 54, 46), (46, 48, 54, 48)),
    "shelter": ((30, 48, 70, 48), (34, 49, 66, 49), (46, 55, 54, 46), (46, 68, 54, 47)),
    "marker": ((40, 55, 60, 54), (37, 50, 60, 54), (31, 29, 60, 55), (37, 44, 60, 55)),
}


def synthetic(word, scale=1.0, offset=0):
    keys = KEYS[word]
    frames = []
    for index in range(19):
        part = min(index // 6, 2)
        t = (index - part * 6) / 6
        lx, ly, rx, ry = (a + (b - a) * t for a, b in zip(keys[part], keys[part + 1]))
        joints = {
            "left_shoulder": (40, 35), "right_shoulder": (60, 35), "hip": (50, 67),
            "left_elbow": ((lx + 40) / 2 - 3, (ly + 35) / 2 + 5),
            "right_elbow": ((rx + 60) / 2 + 3, (ry + 35) / 2 + 5),
            "left_wrist": (lx, ly), "right_wrist": (rx, ry),
        }
        frames.append({"at": index * 75, "joints": {
            key: (round(x * scale + offset, 5), round(y * scale, 5))
            for key, (x, y) in joints.items()
        }})
    return parse_clip({"frames": frames})


DEMOS = {
    "opening": ("展腕短片", "适合比较主动作腕位。", lambda: synthetic("wing", 1.04, 0)),
    "overlap": ("腕位误判短片", "情境是把种子留给下次排练。先查看模型首选，再由教师确认。", lambda: synthetic("wing", .95, 3)),
    "closing": ("合拢短片", "观察两腕靠拢后的左腕。", lambda: synthetic("shelter", 1.12, -2)),
    "single": ("单腕短片", "注意静止一侧。", lambda: synthetic("marker", 1.08, 1)),
    "trap-seed": ("低腕误判片（纠偏错例）",
                  "右腕横向展开与运动长度接近开翼，原规则首选开翼；但主动作右腕保持留籽的低腕位。"
                  "教师确认留籽后，可作为同形组纠偏的错例出处。",
                  lambda: trap_seed()),
    "seed-direct": ("留籽动作片（低腕正例）",
                    "主动作右腕保持低位、小幅向外。启用「主动作·右腕高度」纠偏后载入，"
                    "应按区别把建议调整为留籽，并给出实际读数与两条出处。",
                    lambda: synthetic("seed", 1.06, 1)),
}


def trap_seed():
    """A teaching miss that the aggregate adapter ranks as ``wing``.

    The right-wrist X path (horizontal travel, path length, spread) follows the
    wing keyframes, but during the 主动作 phase (frames 6–11 of the 19-frame
    sample) the right-wrist Y follows the seed keyframes, so the selected
    ``right_height`` distinction stays on the seed side while the weighted
    full-feature ranking still prefers 开翼.
    """
    wing_frames = synthetic("wing").record()["frames"]
    seed_frames = synthetic("seed").record()["frames"]
    frames = []
    for index, (wing_frame, seed_frame) in enumerate(zip(wing_frames, seed_frames)):
        joints = dict(wing_frame["joints"])
        wing_wrist = wing_frame["joints"]["right_wrist"]
        seed_wrist = seed_frame["joints"]["right_wrist"]
        if 6 <= index < 12:
            # Keep wing's horizontal path (the aggregate still reads 开翼) but
            # use seed's low image-Y during the stroke phase (the distinction).
            joints["right_wrist"] = [wing_wrist[0], seed_wrist[1]]
        frames.append({"at": wing_frame["at"], "joints": joints})
    return parse_clip({"frames": frames})


class Library:
    def __init__(self, path):
        self.path = path
        with self.write() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS clips (
                    id TEXT PRIMARY KEY, payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS reviews (
                    id INTEGER PRIMARY KEY, clip_id TEXT NOT NULL REFERENCES clips(id),
                    word_id TEXT NOT NULL, rationale TEXT NOT NULL, suggestions TEXT NOT NULL,
                    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS exercises (
                    id INTEGER PRIMARY KEY, review_id INTEGER NOT NULL UNIQUE REFERENCES reviews(id),
                    data TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS attempts (
                    id INTEGER PRIMARY KEY, exercise_id INTEGER NOT NULL REFERENCES exercises(id),
                    choice TEXT NOT NULL, correct INTEGER NOT NULL
                );
            """)

    @contextmanager
    def write(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def put(self, clip):
        clip_id = clip.identity
        with self.write() as db:
            db.execute("INSERT OR IGNORE INTO clips VALUES (?, ?)", (clip_id, clip.encode()))
        return clip_id

    def get(self, clip_id):
        with self.write() as db:
            row = db.execute("SELECT payload FROM clips WHERE id = ?", (clip_id,)).fetchone()
        if row is None:
            raise KeyError("找不到源片")
        return parse_clip(json.loads(row["payload"]))

    def vocabulary(self):
        return WORDS

    def exemplar(self, word_id):
        if word_id not in WORDS:
            raise KeyError("找不到词条")
        return synthetic(word_id)

    def sample(self, name):
        if name not in DEMOS:
            raise KeyError("找不到试片")
        title, note, build = DEMOS[name]
        clip = build()
        return {"id": self.put(clip), "title": title, "note": note}
