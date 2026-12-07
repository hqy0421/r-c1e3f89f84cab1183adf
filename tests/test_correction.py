"""Tests for the homograph-group correction governance and adjustment flow."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from stagevocab.library import synthetic
from stagevocab.web import Studio, make_server


class CorrectionHTTPTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "lesson.sqlite3"
        self.server = make_server(self.path, "127.0.0.1", 0)
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def stop(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()

    def api(self, path, payload=None):
        args = {} if payload is None else {
            "data": json.dumps(payload).encode(),
            "headers": {"Content-Type": "application/json"},
        }
        with urlopen(Request(self.url + "/api" + path, **args), timeout=3) as response:
            return json.load(response)

    def expect_error(self, path, payload, code=400):
        with self.assertRaises(HTTPError) as failure:
            self.api(path, payload)
        self.assertEqual(failure.exception.code, code)
        return json.loads(failure.exception.read().decode())["error"]

    def make_anchor_pair(self, miss_demo="trap-seed", ref_demo="opening"):
        """Create the governed pair: one 错例 (seed, original top wing) and one
        判对参考 (wing, original top wing), both in the 展腕 group."""
        miss_demo_record = self.api("/demos/" + miss_demo)
        miss_inspect = self.api("/clips/" + miss_demo_record["id"])
        self.assertEqual(miss_inspect["ranking"][0]["word"]["id"], "wing")
        miss = self.api("/reviews", {
            "clip_id": miss_demo_record["id"], "word_id": "seed",
            "rationale": "课堂语境是留籽，记录为纠偏错例",
        })
        self.assertEqual(miss["outcome"], "错例")
        self.assertEqual(miss["proposed"]["id"], "wing")

        ref_demo_record = self.api("/demos/" + ref_demo)
        ref = self.api("/reviews", {
            "clip_id": ref_demo_record["id"], "word_id": "wing",
            "rationale": "开翼动作判对参考",
        })
        self.assertEqual(ref["outcome"], "一致")
        self.assertEqual(ref["proposed"]["id"], "wing")
        return miss, ref

    def enable_wrist_height(self, miss, ref):
        return self.api("/corrections/enable", {
            "miss_review_id": miss["id"],
            "reference_review_id": ref["id"],
            "phase": "主动作", "metric": "right_height",
        })["policy"]

    def test_catalog_exposes_correction_teaching_demos(self):
        catalog = self.api("/catalog")
        ids = {demo["id"] for demo in catalog["demos"]}
        self.assertIn("trap-seed", ids)
        self.assertIn("seed-direct", ids)
        trap = self.api("/clips/" + self.api("/demos/trap-seed")["id"])
        self.assertEqual(trap["ranking"][0]["word"]["id"], "wing")
        self.assertAlmostEqual(
            trap["phases"][1]["values"]["right_height"], -0.8583, places=3)

    def test_groups_pair_words_by_family_and_list_anchor_reviews(self):
        miss, ref = self.make_anchor_pair()
        overview = self.api("/corrections")
        group_ids = {group["id"] for group in overview["groups"]}
        self.assertEqual(group_ids, {"seed-wing", "gather-shelter"})
        group = next(group for group in overview["groups"] if group["id"] == "seed-wing")
        self.assertEqual([word["id"] for word in group["words"]], ["seed", "wing"])
        self.assertEqual([row["id"] for row in group["misses"]], [miss["id"]])
        self.assertEqual([row["id"] for row in group["correct_references"]], [ref["id"]])
        self.assertIsNone(group["policy"])

    def test_preview_reports_real_readings_and_supported_distinctions(self):
        miss, ref = self.make_anchor_pair()
        preview = self.api("/corrections/preview", {
            "miss_review_id": miss["id"], "reference_review_id": ref["id"]})
        self.assertEqual(preview["group"]["id"], "seed-wing")
        chosen = next(row for row in preview["distinctions"]
                      if row["phase"] == "主动作" and row["metric"] == "right_height")
        self.assertTrue(chosen["supported"])
        self.assertAlmostEqual(chosen["miss_value"], -0.858333, places=4)
        self.assertAlmostEqual(chosen["reference_value"], -0.341667, places=4)
        self.assertAlmostEqual(chosen["cutoff"], -0.6, places=4)
        self.assertGreaterEqual(chosen["gap"], 0.05)
        # The two source views carry actual per-phase metric readings.
        self.assertAlmostEqual(
            preview["miss"]["readings"]["主动作"]["right_height"], -0.858333, places=4)
        self.assertEqual(preview["miss"]["review_id"], miss["id"])
        self.assertEqual(preview["reference"]["clip_id"], ref["clip_id"])

    def test_enable_requires_two_reviews_same_group_and_right_roles(self):
        self.expect_error("/corrections/enable", {
            "miss_review_id": 999, "reference_review_id": 1,
            "phase": "主动作", "metric": "right_height"}, code=404)

        miss, ref = self.make_anchor_pair()
        # Swapping roles: the 判对 record cannot serve as the miss anchor.
        error = self.expect_error("/corrections/enable", {
            "miss_review_id": ref["id"], "reference_review_id": miss["id"],
            "phase": "主动作", "metric": "right_height"})
        self.assertIn("错例", error)

        # Two 一致 records cannot form the governed pair.
        seed_demo = self.api("/demos/seed-direct")
        seed_review = self.api("/reviews", {
            "clip_id": seed_demo["id"], "word_id": "seed", "rationale": "判对 seed"})
        self.assertEqual(seed_review["outcome"], "一致")
        self.expect_error("/corrections/enable", {
            "miss_review_id": seed_review["id"], "reference_review_id": ref["id"],
            "phase": "主动作", "metric": "right_height"})

        # Cross-family pair (展腕 seed vs 合拢 shelter).
        closing = self.api("/demos/closing")
        shelter_review = self.api("/reviews", {
            "clip_id": closing["id"], "word_id": "shelter", "rationale": "合拢参考"})
        self.assertEqual(shelter_review["outcome"], "一致")
        self.expect_error("/corrections/enable", {
            "miss_review_id": miss["id"], "reference_review_id": shelter_review["id"],
            "phase": "主动作", "metric": "right_height"})

        # Unknown metric/phase are rejected.
        self.expect_error("/corrections/enable", {
            "miss_review_id": miss["id"], "reference_review_id": ref["id"],
            "phase": "主动作", "metric": "not_a_metric"})
        self.assertEqual(self.api("/corrections")["policies"], [])

    def test_unsupported_distinction_is_refused_and_nothing_is_stored(self):
        miss, ref = self.make_anchor_pair()
        # Seed and wing share the left-wrist trajectory exactly: no separation.
        error = self.expect_error("/corrections/enable", {
            "miss_review_id": miss["id"], "reference_review_id": ref["id"],
            "phase": "主动作", "metric": "left_height"})
        self.assertIn("没有被两条出处的实际读数分开", error)
        self.assertEqual(self.api("/corrections")["policies"], [])

    def test_baseline_overlap_and_opening_have_identical_readings(self):
        # The frozen baseline miss (overlap confirmed seed) is wing-motion and
        # the opening reference is also wing-motion: the gate must refuse any
        # scalar distinction rather than invent one.
        overlap = self.api("/demos/overlap")
        miss = self.api("/reviews", {
            "clip_id": overlap["id"], "word_id": "seed", "rationale": "README 错例"})
        opening = self.api("/demos/opening")
        ref = self.api("/reviews", {
            "clip_id": opening["id"], "word_id": "wing", "rationale": "开翼参考"})
        preview = self.api("/corrections/preview", {
            "miss_review_id": miss["id"], "reference_review_id": ref["id"]})
        self.assertEqual(preview["supported"], [])
        self.expect_error("/corrections/enable", {
            "miss_review_id": miss["id"], "reference_review_id": ref["id"],
            "phase": "主动作", "metric": "right_height"})

    def test_hit_adjusts_suggestion_with_readings_and_two_sources(self):
        miss, ref = self.make_anchor_pair()
        policy = self.enable_wrist_height(miss, ref)
        self.assertTrue(policy["enabled"])
        self.assertEqual(policy["group_id"], "seed-wing")
        self.assertEqual([source["role"] for source in policy["sources"]],
                         ["错例", "判对参考"])
        self.assertEqual([source["review_id"] for source in policy["sources"]],
                         [miss["id"], ref["id"]])

        # A fresh seed-side clip hits the miss side: suggestion becomes seed.
        new_clip = self.api("/clips", synthetic("seed", 1.07, 2).record())["id"]
        inspected = self.api("/clips/" + new_clip)
        self.assertEqual(inspected["ranking"][0]["word"]["id"], "seed")  # raw rule
        correction = inspected["correction"]
        self.assertTrue(correction["hit"])
        self.assertEqual(correction["side"], "miss")
        self.assertEqual(correction["promoted"]["id"], "seed")
        self.assertEqual(correction["adjusted_ranking"][0]["word"]["id"], "seed")
        self.assertIs(correction["adjusted_ranking"][0]["corrected"], True)
        self.assertEqual(correction["reading"]["metric"], "right_height")
        self.assertAlmostEqual(correction["reading"]["value"], -0.8583, places=3)
        self.assertAlmostEqual(correction["reading"]["cutoff"], -0.6, places=3)
        self.assertIn("right_height", correction["reading"]["readings"])
        self.assertEqual(len(correction["sources"]), 2)
        self.assertEqual({source["review_id"] for source in correction["sources"]},
                         {miss["id"], ref["id"]})
        self.assertEqual({source["clip_id"] for source in correction["sources"]},
                         {miss["clip_id"], ref["clip_id"]})

        # The original miss clip itself is re-judged: raw rule says wing, the
        # enabled correction promotes seed.
        trap_inspected = self.api("/clips/" + miss["clip_id"])
        self.assertEqual(trap_inspected["ranking"][0]["word"]["id"], "wing")
        trap_correction = trap_inspected["correction"]
        self.assertTrue(trap_correction["hit"])
        self.assertEqual(trap_correction["adjusted_ranking"][0]["word"]["id"], "seed")

        # A wing-side clip hits the reference side and stays with wing.
        wing_clip = self.api("/clips", synthetic("wing", 1.03, -1).record())["id"]
        wing_correction = self.api("/clips/" + wing_clip)["correction"]
        self.assertTrue(wing_correction["hit"])
        self.assertEqual(wing_correction["side"], "reference")
        self.assertEqual(wing_correction["promoted"]["id"], "wing")

    def test_disable_restores_original_rule_and_reenable_works(self):
        miss, ref = self.make_anchor_pair()
        policy = self.enable_wrist_height(miss, ref)
        trap_before = self.api("/clips/" + miss["clip_id"])
        self.assertEqual(trap_before["correction"]["adjusted_ranking"][0]["word"]["id"], "seed")

        disabled = self.api("/corrections/disable", {"group_id": policy["group_id"]})["policy"]
        self.assertFalse(disabled["enabled"])
        trap_after = self.api("/clips/" + miss["clip_id"])
        self.assertIsNone(trap_after["correction"])
        self.assertEqual(trap_after["ranking"][0]["word"]["id"], "wing")

        # Toggle back on by group id, then the adjustment returns.
        enabled = self.api("/corrections/set-enabled", {
            "group_id": policy["group_id"], "enabled": True})["policy"]
        self.assertTrue(enabled["enabled"])
        trap_reenabled = self.api("/clips/" + miss["clip_id"])
        self.assertEqual(trap_reenabled["correction"]["adjusted_ranking"][0]["word"]["id"], "seed")

        # The REST-style by-id route also toggles.
        self.api(f"/corrections/{policy['id']}/disable", {})
        self.assertIsNone(self.api("/clips/" + miss["clip_id"])["correction"])

    def test_confirmation_snapshot_keeps_distinction_after_disable(self):
        miss, ref = self.make_anchor_pair()
        policy = self.enable_wrist_height(miss, ref)

        # A confirmation made while correction is active stores the distinction.
        new_clip = self.api("/clips", synthetic("seed", 1.1, 0).record())["id"]
        record = self.api("/reviews", {
            "clip_id": new_clip, "word_id": "seed", "rationale": "纠偏生效期间确认"})
        self.assertEqual(record["outcome"], "一致")
        self.assertIsNotNone(record["correction"])
        self.assertTrue(record["correction"]["hit"])
        snapshot_distinction = record["correction"]["policy"]["distinction"]
        self.assertEqual(snapshot_distinction["metric"], "right_height")
        self.assertEqual(snapshot_distinction["phase"], "主动作")
        snapshot_sources = record["correction"]["policy"]["sources"]
        self.assertEqual([source["review_id"] for source in snapshot_sources],
                         [miss["id"], ref["id"]])

        # The two anchor records predate the policy and carry no snapshot.
        reviews = self.api("/reviews")
        anchors = {row["id"]: row for row in reviews if row["id"] in (miss["id"], ref["id"])}
        self.assertIsNone(anchors[miss["id"]]["correction"])
        self.assertIsNone(anchors[ref["id"]]["correction"])

        # Turn correction off: new confirmations are pure original-rule records,
        # but the earlier confirmation still shows the distinction used then.
        self.api("/corrections/disable", {"group_id": policy["group_id"]})
        later_clip = self.api("/clips", synthetic("wing", 1.0, 0).record())["id"]
        later = self.api("/reviews", {
            "clip_id": later_clip, "word_id": "wing", "rationale": "关闭后确认"})
        self.assertIsNone(later["correction"])

        listed = {row["id"]: row for row in self.api("/reviews")}
        kept = listed[record["id"]]
        self.assertIsNotNone(kept["correction"])
        self.assertEqual(kept["correction"]["policy"]["distinction"]["metric"],
                         "right_height")
        self.assertEqual(kept["correction"]["reading"]["metric"], "right_height")

    def test_policy_persists_across_studio_instances(self):
        miss, ref = self.make_anchor_pair()
        policy = self.enable_wrist_height(miss, ref)
        # A fresh Studio on the same SQLite file sees the stored rule.
        studio = Studio(self.path)
        stored = studio.corrections.get_policy(policy["group_id"])
        self.assertTrue(stored["enabled"])
        self.assertEqual(stored["distinction"]["metric"], "right_height")
        self.assertEqual(len(stored["sources"]), 2)
        # The library still resolves both source clips.
        self.assertEqual(studio.library.get(miss["clip_id"]).identity, miss["clip_id"])


if __name__ == "__main__":
    unittest.main()
