from unittest import TestCase

from app.domain.contracts import POLICY, RECORDS
from app.domain.engine import evaluate
from app.domain.workflow import apply


class ReturnReasonTests(TestCase):
    def search(self, text, channel="web", **fields):
        return evaluate({"text": text, "channel": channel, **fields}, RECORDS, POLICY, {})

    def test_channel_term_does_not_leak(self):
        self.assertEqual(self.search("裂角")["items"][0]["id"], "RT-BREAK")
        self.assertEqual(self.search("裂角", "phone")["items"], [])

    def test_unicode_punctuation_has_evidence_after_normalization(self):
        match = self.search("寄错，缺配件")["items"][0]["evidence"][0]
        self.assertEqual((match["start"], match["end"], match["canonical"]), (0, 2, "寄错"))

    def test_negation_stops_within_its_clause(self):
        result = self.search("不是运输破裂；破裂")
        self.assertEqual([hit["start"] for hit in result["items"][0]["evidence"]], [7])

    def test_unknown_seal_prompts_for_inspection(self):
        result = self.search("不合适")
        self.assertEqual(result["pending_codes"], ["RT-OPEN", "RT-SEALED"])
        self.assertTrue(result["question"])

    def test_sealed_false_is_distinct_from_no_answer(self):
        self.assertEqual(self.search("不合适", sealed=False)["items"][0]["route"], "open-box-review")

    def test_conflicting_equal_terms_do_not_pick_by_id(self):
        result = self.search("寄错、断裂")
        self.assertEqual(result["items"], [])
        self.assertEqual(result["pending_codes"], ["RT-BREAK", "RT-WRONG"])

    def test_preview_binds_edition_and_does_not_publish(self):
        payload = {"edition": 1, "channel": "counter", "from": "爆边", "to": "箱角碎"}
        preview = apply("preview_terms", payload, RECORDS, POLICY, {})
        self.assertNotIn("policy", preview)
        self.assertTrue(all(row["after"] == ["RT-BREAK"] for row in preview["response"]["comparisons"]))
        with self.assertRaisesRegex(ValueError, "版号"):
            apply("activate_term", {**payload, "edition": 0}, RECORDS, POLICY, {})

    def test_bad_catalog_row_is_skipped_without_masking_good_result(self):
        result = evaluate({"text": "寄错"}, [*RECORDS, {"id": "damaged", "terms": "寄错"}], POLICY, {})
        self.assertEqual(result["bad_rows"], 1)
        self.assertEqual(result["items"][0]["id"], "RT-WRONG")

    def test_retirement_preserves_global_rule(self):
        output = apply("retire_term", {"edition": 1, "channel": "web", "from": "裂角"}, RECORDS, POLICY, {})
        result = evaluate({"text": "错款"}, RECORDS, output["policy"], {})
        self.assertEqual(result["items"][0]["id"], "RT-WRONG")
