"""Teacher decisions and their original suggestion evidence."""

import json

class ReviewDesk:
    def __init__(self, library, suggestions, corrections=None):
        self.library = library
        self.suggestions = suggestions
        # Optional CorrectionDesk: when a correction rule is enabled the
        # confirmation stores the distinction that was in force at that moment.
        self.corrections = corrections

    def confirm(self, clip_id, word_id, rationale):
        vocab = self.library.vocabulary()
        if not isinstance(word_id, str) or word_id not in vocab:
            raise ValueError("请选择词库中的一个词义")
        if not isinstance(rationale, str) or len(rationale.strip()) > 400:
            raise ValueError("确认说明最多 400 字")
        clip = self.library.get(clip_id)
        ranked = self.suggestions.for_clip(clip)
        correction = None
        if self.corrections is not None:
            correction = self.corrections.snapshot(clip, ranked)
        evidence = {"adapter": self.suggestions.adapter_name, "rows": ranked,
                    "correction": correction}
        with self.library.write() as db:
            cursor = db.execute(
                "INSERT INTO reviews (clip_id, word_id, rationale, suggestions) VALUES (?, ?, ?, ?)",
                (clip_id, word_id, rationale.strip(), json.dumps(evidence, ensure_ascii=False)),
            )
            review_id = cursor.lastrowid
        return self.get(review_id)

    def get(self, review_id):
        with self.library.write() as db:
            row = db.execute("SELECT * FROM reviews WHERE id = ?", (review_id,)).fetchone()
        if row is None:
            raise KeyError("找不到确认记录")
        return self.describe(row)

    def list(self, clip_id=None, misses_only=False):
        sql, args = "SELECT * FROM reviews", ()
        if clip_id is not None:
            sql += " WHERE clip_id = ?"
            args = (clip_id,)
        with self.library.write() as db:
            rows = db.execute(sql + " ORDER BY id DESC", args).fetchall()
        records = [self.describe(row) for row in rows]
        return [row for row in records if row["outcome"] == "错例"] if misses_only else records

    def describe(self, row):
        data = dict(row)
        snapshot = json.loads(data.pop("suggestions"))
        ranked = snapshot["rows"]
        head = ranked[0]["word"] if ranked else None
        word = self.library.vocabulary()[data.pop("word_id")]
        data.update(
            word=word.record(), proposed=head, ranking=ranked, adapter=snapshot["adapter"],
            correction=snapshot.get("correction"),
            outcome="无建议" if head is None else "一致" if head["id"] == word.id else "错例",
        )
        return data
