"""Homograph-group correction built from one miss and one correct reference.

A 同形组 is a pair of vocabulary words that share a confusable gesture family
(``Word.family``).  Correction is a teacher-governed overlay on top of the
deterministic joint-distance adapter:

* Enabling is allowed only when two confirmed reviews are named — one 错例
  (the original rule proposed the other group word) and one 判对参考 (the
  original rule's top matched the teacher) — the two reviews must anchor the
  two different words of the same group, and their *actual phase readings*
  must separate the teacher-selected action distinction.
* A new clip only gets an adjusted suggestion when its reading crosses the
  learned cutoff ("命中这个区别").  The result carries the clip's actual joint
  readings and the two source confirmations (两条出处).
* Disabling keeps every stored rule and every confirmation snapshot; new clips
  fall back to the original adapter ranking, while old reviews still record
  which distinction was in force when they were confirmed.
"""

import json

from stagevocab.motion import METRICS, PHASES, phases

# Two anchor readings farther apart than this (body-relative, shoulder-width
# units) count as a distinction the two confirmed clips actually support.
SUPPORT_GAP = 0.05
_EPS = 1e-9

SCHEMA = """
CREATE TABLE IF NOT EXISTS correction_policies (
    id INTEGER PRIMARY KEY,
    group_id TEXT NOT NULL UNIQUE,
    group_label TEXT NOT NULL,
    miss_review_id INTEGER NOT NULL,
    reference_review_id INTEGER NOT NULL,
    phase TEXT NOT NULL,
    metric TEXT NOT NULL,
    miss_value REAL NOT NULL,
    reference_value REAL NOT NULL,
    cutoff REAL NOT NULL,
    gap REAL NOT NULL,
    miss_side TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def review_ref(value, label):
    """Accept a positive review id as JSON number or decimal string."""
    if type(value) is int and not isinstance(value, bool):
        number = value
    elif isinstance(value, str) and value.isascii() and value.isdecimal():
        number = int(value)
    else:
        raise ValueError(label + "须为确认记录编号。")
    if number < 1:
        raise ValueError(label + "须为有效的确认记录编号。")
    return number


def pair_group(first_word, second_word):
    """The homograph pair that two confirmed words belong to, or None."""
    if not isinstance(first_word, dict) or not isinstance(second_word, dict):
        return None
    if first_word.get("id") == second_word.get("id"):
        return None
    if first_word.get("family") != second_word.get("family"):
        return None
    ids = sorted((first_word["id"], second_word["id"]))
    return {"id": "-".join(ids), "label": first_word["family"] + "同形组",
            "family": first_word["family"], "words": [first_word, second_word]}


def _anchor_ids(data):
    if not isinstance(data, dict):
        raise ValueError("请求须为 JSON 对象。")
    miss = data.get("miss_review_id", data.get("miss_id"))
    reference = data.get("reference_review_id",
                        data.get("reference_id", data.get("ref_review_id")))
    return review_ref(miss, "错例出处"), review_ref(reference, "判对参考出处")


class CorrectionDesk:
    """Persisted correction rules and the per-clip adjustment evaluation."""

    def __init__(self, library, reviews=None, suggestions=None):
        self.library = library
        self.reviews = reviews
        self.suggestions = suggestions
        with library.write() as db:
            db.executescript(SCHEMA)

    # ------------------------------------------------------------------ reads
    def _phase_map(self, clip):
        return {part.name: part for part in phases(clip)}

    def source_view(self, review, role):
        """One provenance record: the confirmed clip, word, and real readings."""
        clip = self.library.get(review["clip_id"])
        phase_map = self._phase_map(clip)
        return {
            "role": role,
            "review_id": review["id"],
            "clip_id": review["clip_id"],
            "outcome": review["outcome"],
            "word": review["word"],
            "proposed": review.get("proposed"),
            "recorded_at": review.get("recorded_at"),
            "readings": {
                name: {metric: round(part.values[metric], 6) for metric in METRICS}
                for name, part in phase_map.items()
            },
        }

    def distinction_rows(self, miss, reference):
        """Every phase/metric candidate with the two anchors' actual readings."""
        miss_phases = self._phase_map(self.library.get(miss["clip_id"]))
        ref_phases = self._phase_map(self.library.get(reference["clip_id"]))
        rows = []
        for phase in PHASES:
            for metric in METRICS:
                miss_value = miss_phases[phase].values[metric]
                ref_value = ref_phases[phase].values[metric]
                gap = abs(miss_value - ref_value)
                rows.append({
                    "phase": phase,
                    "metric": metric,
                    "label": METRICS[metric],
                    "miss_value": round(miss_value, 6),
                    "reference_value": round(ref_value, 6),
                    "cutoff": round((miss_value + ref_value) / 2, 6),
                    "gap": round(gap, 6),
                    "miss_side": "high" if miss_value > ref_value else "low",
                    "supported": gap >= SUPPORT_GAP,
                })
        return rows

    # ------------------------------------------------------------------ gate
    def validate_pair(self, miss_id, reference_id):
        if self.reviews is None:
            raise RuntimeError("纠偏需要复核记录台。")
        miss = self.reviews.get(miss_id)
        reference = self.reviews.get(reference_id)
        if miss["id"] == reference["id"]:
            raise ValueError("错例出处与判对参考须是两条不同的确认记录。")
        if miss["outcome"] != "错例":
            raise ValueError(
                "确认 #%s 是「%s」而非错例（原首选为 %s），不能作为错例出处。"
                % (miss["id"], miss["outcome"],
                   (miss.get("proposed") or {}).get("label", "无")))
        if reference["outcome"] != "一致":
            raise ValueError(
                "确认 #%s 不是判对记录（结果为「%s」），不能作为判对参考。"
                % (reference["id"], reference["outcome"]))
        group = pair_group(miss["word"], reference["word"])
        if group is None:
            raise ValueError(
                "两条确认不属于同一同形组：须来自同一家族且确认两个不同词义。")
        proposed = miss.get("proposed")
        if proposed is None or proposed["id"] != reference["word"]["id"]:
            raise ValueError(
                "错例 #%s 的原首选「%s」与判对参考确认的「%s」不是同一条词义，"
                "两条出处无法锚定同一组动作区别。"
                % (miss["id"], (proposed or {}).get("label", "无建议"),
                   reference["word"]["label"]))
        return miss, reference, group

    def preview(self, data):
        miss_id, reference_id = _anchor_ids(data)
        miss, reference, group = self.validate_pair(miss_id, reference_id)
        distinctions = self.distinction_rows(miss, reference)
        return {
            "group": group,
            "miss": self.source_view(miss, "错例"),
            "reference": self.source_view(reference, "判对参考"),
            "support_gap": SUPPORT_GAP,
            "distinctions": distinctions,
            "supported": [row for row in distinctions if row["supported"]],
        }

    # ------------------------------------------------------------- persistence
    def _row_to_policy(self, row):
        policy = dict(row)
        policy["enabled"] = bool(policy["enabled"])
        miss = self.reviews.get(policy["miss_review_id"]) if self.reviews else None
        reference = (self.reviews.get(policy["reference_review_id"])
                     if self.reviews else None)
        pair = [miss["word"]["id"], reference["word"]["id"]] if miss and reference else []
        return {
            "id": policy["id"],
            "group_id": policy["group_id"],
            "group_label": policy["group_label"],
            "enabled": policy["enabled"],
            "pair": pair,
            "distinction": {
                "phase": policy["phase"],
                "metric": policy["metric"],
                "label": METRICS[policy["metric"]],
                "miss_value": policy["miss_value"],
                "reference_value": policy["reference_value"],
                "cutoff": policy["cutoff"],
                "gap": policy["gap"],
                "miss_side": policy["miss_side"],
                "support_gap": SUPPORT_GAP,
            },
            "sources": [
                self._source_brief(miss, "错例"),
                self._source_brief(reference, "判对参考"),
            ] if miss and reference else [],
            "created_at": policy["created_at"],
            "updated_at": policy["updated_at"],
        }

    @staticmethod
    def _source_brief(review, role):
        return {
            "role": role,
            "review_id": review["id"],
            "clip_id": review["clip_id"],
            "outcome": review["outcome"],
            "word": review["word"],
            "proposed": review.get("proposed"),
            "recorded_at": review.get("recorded_at"),
        }

    def list_policies(self):
        with self.library.write() as db:
            rows = db.execute(
                "SELECT * FROM correction_policies ORDER BY id").fetchall()
        return [self._row_to_policy(row) for row in rows]

    def get_policy(self, group_id):
        with self.library.write() as db:
            row = db.execute(
                "SELECT * FROM correction_policies WHERE group_id = ?",
                (group_id,)).fetchone()
        if row is None:
            raise KeyError("找不到该同形组的纠偏规则")
        return self._row_to_policy(row)

    def get_policy_by_id(self, policy_id):
        if type(policy_id) is not int:
            policy_id = review_ref(policy_id, "纠偏规则编号")
        with self.library.write() as db:
            row = db.execute(
                "SELECT * FROM correction_policies WHERE id = ?",
                (policy_id,)).fetchone()
        if row is None:
            raise KeyError("找不到纠偏规则")
        return self._row_to_policy(row)

    def enable(self, data):
        miss_id, reference_id = _anchor_ids(data)
        raw_distinction = data.get("distinction")
        distinction = raw_distinction if isinstance(raw_distinction, dict) else data
        phase = distinction.get("phase")
        metric = distinction.get("metric")
        if phase not in PHASES:
            raise ValueError("请选择动作区别所在阶段（预备、主动作或收势）。")
        if metric not in METRICS:
            raise ValueError("请选择一个已支持的关节读数指标。")
        miss, reference, group = self.validate_pair(miss_id, reference_id)
        chosen = next(row for row in self.distinction_rows(miss, reference)
                      if row["phase"] == phase and row["metric"] == metric)
        if not chosen["supported"]:
            raise ValueError(
                "选定区别「%s · %s」没有被两条出处的实际读数分开：错例读数 %+.4f、"
                "判对参考读数 %+.4f，间隔 %.4f（至少 %.2f 才算支持）。"
                "请改选别的动作区别，或换用真正体现差异的两条确认片。"
                % (phase, METRICS[metric], chosen["miss_value"],
                   chosen["reference_value"], chosen["gap"], SUPPORT_GAP))
        with self.library.write() as db:
            db.execute(
                """
                INSERT INTO correction_policies (
                    group_id, group_label, miss_review_id, reference_review_id,
                    phase, metric, miss_value, reference_value, cutoff, gap,
                    miss_side, enabled, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, CURRENT_TIMESTAMP)
                ON CONFLICT(group_id) DO UPDATE SET
                    group_label = excluded.group_label,
                    miss_review_id = excluded.miss_review_id,
                    reference_review_id = excluded.reference_review_id,
                    phase = excluded.phase, metric = excluded.metric,
                    miss_value = excluded.miss_value,
                    reference_value = excluded.reference_value,
                    cutoff = excluded.cutoff, gap = excluded.gap,
                    miss_side = excluded.miss_side, enabled = 1,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (group["id"], group["label"], miss["id"], reference["id"],
                 phase, metric, chosen["miss_value"], chosen["reference_value"],
                 chosen["cutoff"], chosen["gap"], chosen["miss_side"]))
            row = db.execute(
                "SELECT * FROM correction_policies WHERE group_id = ?",
                (group["id"],)).fetchone()
        return self._row_to_policy(row)

    def set_enabled(self, group_id, enabled):
        if not isinstance(group_id, str) or not group_id:
            raise ValueError("需要同形组标识。")
        if type(enabled) is not bool:
            raise ValueError("启用状态须为 true 或 false。")
        with self.library.write() as db:
            cursor = db.execute(
                "UPDATE correction_policies SET enabled = ?, "
                "updated_at = CURRENT_TIMESTAMP WHERE group_id = ?",
                (1 if enabled else 0, group_id))
            if cursor.rowcount == 0:
                raise KeyError("找不到该同形组的纠偏规则")
            row = db.execute(
                "SELECT * FROM correction_policies WHERE group_id = ?",
                (group_id,)).fetchone()
        return self._row_to_policy(row)

    def set_enabled_payload(self, data, enabled):
        if not isinstance(data, dict):
            raise ValueError("请求须为 JSON 对象。")
        group_id = data.get("group_id")
        if group_id is None and data.get("id") is not None:
            group_id = self.get_policy_by_id(data["id"])["group_id"]
        if not isinstance(group_id, str) or not group_id:
            raise ValueError("需要同形组标识或纠偏规则编号。")
        return self.set_enabled(group_id, enabled)

    def disable(self, data):
        return self.set_enabled_payload(data, False)

    # ------------------------------------------------------------ group view
    def _review_brief(self, review):
        return {
            "id": review["id"], "outcome": review["outcome"],
            "clip_id": review["clip_id"],
            "word": review["word"], "proposed": review.get("proposed"),
            "rationale": review.get("rationale", ""),
            "recorded_at": review.get("recorded_at"),
        }

    def groups(self):
        vocab = self.library.vocabulary()
        families = {}
        for word in vocab.values():
            families.setdefault(word.family, []).append(word.record())
        reviews = self.reviews.list() if self.reviews is not None else []
        policies = {policy["group_id"]: policy for policy in self.list_policies()}
        result = []
        for family, words in families.items():
            if len(words) < 2:
                continue
            words = sorted(words, key=lambda word: word["id"])
            group_id = "-".join(word["id"] for word in words)
            group_reviews = [r for r in reviews if r["word"]["family"] == family]
            misses = [
                r for r in group_reviews
                if r["outcome"] == "错例" and r.get("proposed")
                and r["proposed"]["family"] == family
            ]
            correct = [r for r in group_reviews if r["outcome"] == "一致"]
            result.append({
                "id": group_id,
                "label": family + "同形组",
                "family": family,
                "words": words,
                "reviews": [self._review_brief(r) for r in group_reviews],
                "misses": [self._review_brief(r) for r in misses],
                "correct_references": [self._review_brief(r) for r in correct],
                "policy": policies.get(group_id),
            })
        return result

    def overview(self):
        return {"groups": self.groups(), "policies": self.list_policies()}

    # ------------------------------------------------------------- evaluation
    def _evaluate_policy(self, clip, policy, ranked):
        distinction = policy["distinction"]
        part = self._phase_map(clip)[distinction["phase"]]
        value = part.values[distinction["metric"]]
        cutoff = distinction["cutoff"]
        if distinction["miss_side"] == "high":
            on_miss_side = value > cutoff + _EPS
            on_ref_side = value < cutoff - _EPS
        else:
            on_miss_side = value < cutoff - _EPS
            on_ref_side = value > cutoff + _EPS
        if on_miss_side:
            side, indicated = "miss", policy["pair"][0] if policy["pair"] else None
        elif on_ref_side:
            side, indicated = "reference", policy["pair"][1] if len(policy["pair"]) > 1 else None
        else:
            side, indicated = "cutoff", None

        adjusted_ranking = None
        promoted = None
        if indicated is not None and ranked:
            rows = [dict(row) for row in ranked]
            for index, row in enumerate(rows):
                row["original_rank"] = index
                row["corrected"] = row["word"]["id"] == indicated
            indicated_row = next(row for row in rows if row["word"]["id"] == indicated)
            adjusted_ranking = [indicated_row,
                                *(row for row in rows if row["word"]["id"] != indicated)]
            promoted = indicated_row["word"]

        miss_review = self.reviews.get(policy["sources"][0]["review_id"])
        reference_review = self.reviews.get(policy["sources"][1]["review_id"])
        return {
            "hit": indicated is not None,
            "side": side,
            "policy": policy,
            "reading": {
                "phase": distinction["phase"],
                "metric": distinction["metric"],
                "label": distinction["label"],
                "value": round(value, 4),
                "cutoff": round(cutoff, 4),
                "miss_value": distinction["miss_value"],
                "reference_value": distinction["reference_value"],
                "gap": distinction["gap"],
                "miss_side": distinction["miss_side"],
                "range": [part.start, part.stop],
                "at": [clip.frames[part.start].at, clip.frames[part.stop - 1].at],
                "readings": {metric: round(part.values[metric], 4) for metric in METRICS},
            },
            "sources": [
                self.source_view(miss_review, "错例"),
                self.source_view(reference_review, "判对参考"),
            ],
            "promoted": promoted,
            "adjusted_ranking": adjusted_ranking,
        }

    def apply(self, clip, ranked=None):
        """Correction block for inspection, or None when no rule is enabled."""
        policies = [policy for policy in self.list_policies() if policy["enabled"]]
        if not policies:
            return None
        if ranked is None and self.suggestions is not None:
            ranked = self.suggestions.for_clip(clip)
        evaluations = [self._evaluate_policy(clip, policy, ranked) for policy in policies]
        hits = [block for block in evaluations if block["hit"]]
        if hits:
            top_id = ranked[0]["word"]["id"] if ranked else None
            for block in hits:
                if top_id in block["policy"]["pair"]:
                    return block
            return hits[0]
        # No crossing: report the rule relevant to the original top word,
        # otherwise the first enabled rule, so the UI can explain "未命中".
        if ranked:
            top_id = ranked[0]["word"]["id"]
            for block in evaluations:
                if top_id in block["policy"]["pair"]:
                    return block
        return evaluations[0]

    def snapshot(self, clip, ranked):
        """JSON-safe distinction record stored with a teacher confirmation."""
        return self.apply(clip, ranked)


def correction_snapshot_json(desk, clip, ranked):
    """Convenience for review storage: JSON string or None."""
    block = desk.snapshot(clip, ranked) if desk is not None else None
    return json.dumps(block, ensure_ascii=False) if block is not None else None
