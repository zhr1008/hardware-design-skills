import copy
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[1] / "skills/hardware/scripts"
with patch.object(sys, "path", [str(SCRIPTS), *sys.path]):
    import inspect_saved_wiring as inspector
    import check_wiring_labels as labels


def records():
    rows = [
        {"HEADER": b"Altium Designer - Harness Wiring Diagram Binary File Version 1.0"},
        {"RECORD": b"106", "UNIQUEID": b"DEV", "LIBREFERENCE": b"Connector"},
        {"RECORD": b"34", "OWNERINDEX": b"0", "NAME": b"Designator", "TEXT": b"P1"},
        {"RECORD": b"113", "UNIQUEID": b"PIN", "OWNERINDEX": b"0", "DESIGNATOR": b"3", "NAME": b"WAKE",
         "CONNECTEDWIRESUNIQUEIDSCOUNT": b"1", "CONNECTEDWIREUNIQUEID1": b"W1"},
        {"RECORD": b"107", "UNIQUEID": b"W1", "ENDVERTEX1CONNECTEDOBJECTUNIQUEID": b"PIN",
         "CONNECTEDINLINESPLICESUNIQUEIDSCOUNT": b"1", "CONNECTEDINLINESPLICEUNIQUEID1": b"TAP"},
        {"RECORD": b"108", "UNIQUEID": b"TAP", "CONNECTEDOBJECTUNIQUEID": b"W1", "STYLE": b"1",
         "CONNECTEDWIRESUNIQUEIDSCOUNT": b"1", "CONNECTEDWIREUNIQUEID1": b"W2"},
        {"RECORD": b"107", "UNIQUEID": b"W2", "ENDVERTEX1CONNECTEDOBJECTUNIQUEID": b"TAP"},
        {"RECORD": b"41", "OWNERINDEX": b"3", "NAME": b"Gauge", "TEXT": b"2.5mm2",
         "%UTF8%TEXT": "2.5mm²".encode("utf-8")},
        {"RECORD": b"41", "OWNERINDEX": b"3", "NAME": b"Include Cut", "TEXT": b"No"},
    ]
    return [(i - 1, row, set()) for i, row in enumerate(rows)]


class SavedWiring(unittest.TestCase):
    def test_saved_wire_content_checked_even_when_export_claims_the_correct_hash(self):
        raw = records()
        raw[4][1].update(LOCATIONCOUNT=b"2", X1=b"1", Y1=b"4", X2=b"9", Y2=b"4")
        raw[6][1].update(LOCATIONCOUNT=b"2", X1=b"1", Y1=b"2", X2=b"9", Y2=b"2")
        raw[7][1].update({"LOCATION.X": b"5", "LOCATION.X_FRAC": b"25000", "LOCATION.Y": b"6"})
        for name in ("Gauge", "Designator"):
            raw.append((len(raw) - 1, {"RECORD": b"41", "OWNERINDEX": b"3", "TEXT": b"Yes",
                                       "NAME": f"Wire Preset {name} Follow".encode("ascii")}, set()))
        saved = inspector.inspect_records(raw, geometry=True)
        def wire(y, gauge):
            return {"Name": None, "Number": None, "Gauge": gauge, "Excluded": False,
                    "Vertices": [{"X": 10, "Y": y}, {"X": 90, "Y": y}]}
        gauge = {"X": 52.5, "Y": 60, "Orientation": 0, "Hidden": False, "Text": "2.5mm²"}
        export = {"Unit": 1, "Wires": {"W1": wire(40, gauge), "W2": wire(20, None)}}
        def check():
            result = {"issues": [], "drawing_sha256": "same"}
            with patch.object(inspector, "read_saved", return_value=("same", saved)):
                labels.crosscheck_saved(export, result, Path("test.WirDoc"), "ascii")
            return result
        export["Wires"]["W1"]["Follow"] = "Yes"
        self.assertEqual(check()["status"], "pass")
        export["Wires"]["W1"].update(Follow="No", NumberManaged=False, GaugeManaged=False)
        self.assertEqual({x["field"] for x in check()["issues"]}, {"NumberManaged", "GaugeManaged", "Follow"})
        export["Wires"]["W1"].update(Follow="Yes", NumberManaged=True, GaugeManaged=True)
        export["Wires"].pop("W2")
        export["Wires"]["W1"]["Vertices"][1]["X"] = 89
        gauge.update(X=51.5, Text="99AWG")
        self.assertEqual({x["issue"] for x in check()["issues"]},
                         {"saved_wire_set", "saved_wire_vertices", "saved_label_geometry", "saved_label_field"})


    def test_orphan_reverse_claim_on_existing_wire_is_not_unused_pin(self):
        old = records()
        changed = copy.deepcopy(old)
        extra = dict(old[3][1], UNIQUEID=b"OLD", DESIGNATOR=b"5")
        changed.append((8, extra, set()))
        report = inspector.compare(inspector.inspect_records(changed), inspector.inspect_records(old),
                                   {"W1": {"Ends": ["PIN", None]}})
        self.assertEqual(report["status"], "fail")
        self.assertIn({"issue": "member_does_not_terminate_at_point", "wire": "W1", "point": "OLD"},
                      report["issues"])
        extra.pop("CONNECTEDWIREUNIQUEID1")
        extra["CONNECTEDWIRESUNIQUEIDSCOUNT"] = b"0"
        self.assertEqual(inspector.compare(inspector.inspect_records(changed))["status"], "pass")

    def test_open_end_cut_decision_only_required_for_explicit_release_review(self):
        base = ["inspect_saved_wiring.py", "example.WirDoc", "--summary"]
        def run(options, plan):
            with patch.object(sys, "argv", base + options), patch.object(
                inspector, "read_saved", return_value=("sample", inspector.inspect_records(records()))
            ), patch.object(inspector, "read_json", return_value=plan), patch.object(sys, "stdout", io.StringIO()) as out:
                code = inspector.main()
                return code, json.loads(out.getvalue())

        self.assertEqual(run([], None)[0], 0)
        flags = ["--require-open-end-plan", "--expected-wires", "plan.json"]
        plan = {"W1": {"Ends": ["PIN", None], "Include Cut": "No"}, "W2": {"Ends": ["TAP", None]}}
        code, report = run(flags, plan)
        self.assertEqual(code, 2)
        self.assertEqual(report["gaps"], [{"issue": "open_end_plan_missing", "wire": "W2", "end": 2}])
        plan["W2"]["Include Cut"] = "No"
        self.assertEqual(run(flags, plan)[0], 1)

    def test_uid_pin_junction_and_subset_plan(self):
        saved = inspector.inspect_records(records())
        plan = {"W1": {"Gauge": "2.5mm²", "Include Cut": "No", "Skip Smart Numbering": None,
                       "Ends": ["PIN", None], "Inline": ["TAP"]}}
        report = inspector.compare(saved, saved, plan)
        self.assertEqual(report["status"], "pass")
        self.assertEqual(report["end_types"], {"pin": 1, "unassigned": 2, "junction": 1})
        point = report["wires"]["W1"]["ends"][0]
        self.assertEqual((point["device_uid"], point["device"], point["pin"]), ("DEV", "P1", "3"))
        self.assertEqual(report["wires"]["W1"]["inline"][0]["branches"], ["W2"])
        review = report["endpoint_review"]
        self.assertEqual(review["open_end_status"], "open_ends_need_disposition")
        self.assertEqual([(x["wire_uid"], x["end"], x["disposition"]) for x in review["open_ends"]],
                         [("W1", 2, "explicit_open"), ("W2", 2, "needs_disposition")])

    def test_same_uid_different_pin_and_changed_inline_membership(self):
        before = records()
        after = copy.deepcopy(before)
        after[3][1]["DESIGNATOR"] = b"4"
        after[5][1]["CONNECTEDWIREUNIQUEID1"] = b"W1"
        result = inspector.compare(inspector.inspect_records(after), inspector.inspect_records(before))
        self.assertEqual(result["status"], "fail")
        issues = {i["issue"] for i in result["issues"]}
        self.assertTrue({"frozen_connectivity_changed", "missing_reverse_wire_reference",
                         "member_does_not_terminate_at_point"} <= issues)

    def test_unknown_target_and_bad_fallback_are_distinct(self):
        rows = records()
        rows[3][1]["RECORD"] = b"999"
        self.assertEqual(inspector.compare(inspector.inspect_records(rows))["status"], "needs_evidence")
        rows[7][1]["TEXT"] = b"2.5mm?"
        result = inspector.compare(inspector.inspect_records(rows), expected={"W1": {"Gauge": "2.5mm²"}})
        self.assertEqual(result["status"], "fail")
        self.assertIn("legacy_gauge_mismatch", [i["issue"] for i in result["issues"]])


if __name__ == "__main__":
    unittest.main()
