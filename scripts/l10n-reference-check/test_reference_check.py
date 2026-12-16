import unittest

from reference_check import apply_overrides, inspect, plan_links


class ReferenceCheckTests(unittest.TestCase):
    def test_ha_link(self):
        rows = inspect({"a": {"source": "[%key:b::c%]", "sv": "[%key:b::c%]"},
                        "b::c": "Open"}, "ha", True)
        self.assertEqual(rows[0]["action"], "link")
        self.assertEqual(rows[0]["issues"], [])

    def test_ma_uses_lokalise_key_names(self):
        rows = inspect({"a": {"source": "[%key:common::label%]", "sv": "[%key:common.label%]"},
                        "common.label": "Open"}, "ma", True)
        self.assertEqual(rows[0]["target"], "[%key:common.label%]")
        self.assertEqual(rows[0]["issues"], [])

    def test_detects_direct_translation(self):
        rows = inspect({"a": {"source": "[%key:b%]", "sv": "Öppna"}, "b": "Open"}, "ha", True)
        self.assertIn("whole reference differs", rows[0]["issues"])

    def test_inline_references_can_move(self):
        rows = inspect({"a": {"source": "Press [%key:b%] now", "sv": "[%key:b%] nu"},
                        "b": "Open"}, "ha", True)
        self.assertEqual(rows[0]["action"], "translate-with-references")

    def test_cycle_and_missing(self):
        rows = inspect({"a": "[%key:b%]", "b": "[%key:a%] [%key:missing%]"}, "ha")
        self.assertTrue(all(row["action"] == "invalid" for row in rows))
        self.assertTrue(any("cycle:" in issue for issue in rows[0]["issues"]))
        self.assertTrue(any("missing:" in issue for issue in rows[0]["issues"]))

    def test_plan_links_uses_existing_swedish_owner(self):
        records = {"a": {"source": "[%key:b%]", "sv": "Öppna"},
                   "b": {"source": "Open", "sv": "Öppna"}}
        self.assertEqual(plan_links(records, "ha"), [
            {"key": "a", "before": "Öppna", "translation": "[%key:b%]"}])

    def test_plan_rejects_missing_owner_translation_and_cycles(self):
        records = {"a": {"source": "[%key:b%]", "sv": "Öppna"},
                   "b": {"source": "Open", "sv": ""}}
        self.assertEqual(plan_links(records, "ha"), [])
        records["b"] = {"source": "[%key:a%]", "sv": "[%key:a%]"}
        self.assertEqual(plan_links(records, "ha"), [])

    def test_plan_requires_valid_intermediate_link(self):
        records = {"a": {"source": "[%key:b%]", "sv": ""},
                   "b": {"source": "[%key:c%]", "sv": "Öppna"},
                   "c": {"source": "Open", "sv": "Öppna"}}
        self.assertEqual([r["key"] for r in plan_links(records, "ha")], ["b"])

    def test_plan_never_replaces_inline_translation(self):
        records = {"a": {"source": "Press [%key:b%]", "sv": "Tryck på Öppna"},
                   "b": {"source": "Open", "sv": "Öppna"}}
        self.assertEqual(plan_links(records, "ha"), [])

    def test_reviewed_override_is_key_specific(self):
        source = "[%key:missing%]"
        records = {"a": {"source": source, "sv": "[%key:b%]"},
                   "b": {"source": "Open", "sv": "Öppna"}}
        overrides = {"a": {"source": source, "target": "b"}}
        corrected = apply_overrides(records, overrides)
        self.assertEqual(inspect(corrected, "ha", True)[0]["issues"], [])
        self.assertEqual(records["a"]["source"], source)
        with self.assertRaises(ValueError):
            apply_overrides(records, {"a": {"source": "changed", "target": "b"}})
        with self.assertRaises(ValueError):
            apply_overrides(records, {"a": {"source": source, "target": "absent"}})


if __name__ == "__main__":
    unittest.main()
