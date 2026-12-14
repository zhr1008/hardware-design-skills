import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


CHECK = Path(__file__).resolve().parents[1] / "skills/hardware/scripts/check_wiring_labels.py"


def sample():
    def label(text, x, low, high):
        return {"X": x, "Y": 12, "Left": low, "Right": high, "Bottom": 12, "Top": 112,
                "Orientation": 0, "Hidden": False, "Text": text}

    return {"Unit": 1, "Wires": {
        "UID1": {"Name": "唤醒", "Follow": "Yes", "Excluded": None,
                 "Gauge": label("26AWG", 70, 40, 100), "Number": label("W01", 180, 150, 210),
                 "Vertices": [{"X": 0, "Y": 0}, {"X": 400, "Y": 0}]},
        "UID2": {"Name": "直插", "Follow": "No", "Excluded": "Yes", "Gauge": None, "Number": None,
                 "Vertices": [{"X": 0, "Y": 130}, {"X": 400, "Y": 130}]},
    }}


class WiringLabelCli(unittest.TestCase):
    def run_check(self, data, *, baseline=None, plan=None, style=True, group=None):
        with tempfile.TemporaryDirectory() as directory:
            def write(name, value):
                path = Path(directory) / name
                path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
                return str(path)

            args = [sys.executable, "-X", "utf8", "-B", str(CHECK), write("回读.json", data)]
            if baseline is not None:
                args.extend(["--baseline", write("基线.json", baseline)])
            if plan is not None:
                args.extend(["--expected-wires", write("预期.json", plan)])
            if style:
                args.append("--project-follow-style")
            if group is not None:
                args += ["--align-group", group]
            result = subprocess.run(args, capture_output=True, encoding="utf-8")
            return result.returncode, json.loads(result.stdout)

    def test_final_export_requires_current_source_fingerprint(self):
        from hashlib import sha256
        with tempfile.TemporaryDirectory() as directory:
            drawing = Path(directory) / "图.WirDoc"
            drawing.write_bytes(b"fixture baseline")
            export = Path(directory) / "labels.json"
            data = sample()
            def check(expected):
                export.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                result = subprocess.run([sys.executable, "-X", "utf8", "-B", str(CHECK), str(export),
                                         "--drawing", str(drawing)], capture_output=True, encoding="utf-8")
                self.assertEqual(result.returncode, expected, result.stderr + result.stdout)
                return json.loads(result.stdout)
            self.assertEqual(check(2)["gaps"][0]["issue"], "missing_export_drawing_hash")
            data["DrawingSHA256"] = sha256(drawing.read_bytes()).hexdigest()
            # A correctly hashed nonempty placeholder is not a readable drawing.
            self.assertEqual(check(2)["gaps"][0]["issue"], "saved_readback_unavailable")
            drawing.write_bytes(b"newer drawing")
            self.assertEqual(check(1)["issues"][0]["issue"], "stale_label_export")

    def test_clean_and_constrained_style(self):
        data = sample()
        self.assertEqual(self.run_check(data, baseline=data, plan={
            "UID1": {"Comment": "唤醒", "Gauge": "26AWG"}})[0], 0)
        data["Wires"]["UID1"]["Gauge"]["Right"] -= 10
        self.assertEqual(self.run_check(data, style=False)[0], 0)
        self.assertIn("paired_gap_not_50mil", [i["issue"] for i in self.run_check(data)[1]["issues"]])

    def test_group_uses_text_edges_and_rejects_split_rows(self):
        data = sample()
        second = copy.deepcopy(data["Wires"]["UID1"])
        data["Wires"]["UID3"] = second
        for p in second["Vertices"]:
            p["Y"] += 300
        for field in ("Number", "Gauge"):
            for attr in ("Y", "Top", "Bottom"):
                second[field][attr] += 300
        second["Number"].update(Text="LONGER", X=210, Right=270)
        self.assertEqual(self.run_check(data, group="UID1,UID3")[0], 0)
        for field in ("Number", "Gauge"):
            for attr in ("Left", "Right", "X"):
                second[field][attr] += 100
        self.assertEqual(self.run_check(data)[0], 0)
        rc, result = self.run_check(data, group="UID1,UID3")
        self.assertEqual(rc, 1)
        self.assertEqual([item["span_mil"] for item in result["issues"]], [100, 100])
        self.assertEqual(self.run_check(data, group="UID1,UID2")[0], 2)

    def test_follow_style_does_not_pass_blank_text_or_own_line_crossing(self):
        for field in ("Gauge", "Number"):
            data = sample()
            wire = data["Wires"]["UID1"]
            wire[field]["Text"] = "  "
            rc, result = self.run_check(data)
            self.assertEqual(rc, 1)
            self.assertEqual(result["issues"][0]["issue"], "follow_label_blank")
            data = sample()
            data["Wires"]["UID1"][field]["Bottom"] = -5
            self.assertEqual(self.run_check(data, style=False)[0], 0)
            rc, result = self.run_check(data)
            self.assertEqual(rc, 1)
            self.assertEqual(result["issues"][0]["issue"], "label_crosses_own_wire")
            data["Wires"]["UID1"][field]["Bottom"] = 0
            self.assertEqual(self.run_check(data)[0], 0)

    def test_foreign_wire_penetrates_actual_text_box_even_with_correct_alignment(self):
        data = sample()
        for v in data["Wires"]["UID2"]["Vertices"]:
            v["Y"] = 100
        rc, report = self.run_check(data)
        self.assertEqual(rc, 1)
        self.assertEqual([i["issue"] for i in report["issues"]], ["label_crosses_other_wire"] * 2)
        # Touching the rectangle boundary alone does not establish a crossing.
        for v in data["Wires"]["UID2"]["Vertices"]:
            v["Y"] = 112
        self.assertEqual(self.run_check(data)[0], 0)

    def test_changed_fields_exclusions_and_lost_vertices(self):
        initial = sample()
        data = copy.deepcopy(initial)
        data["Wires"]["UID2"]["Name"] = "改动"
        data["Wires"]["UID1"]["Vertices"][1]["X"] = 380
        data["Wires"]["UID1"]["Gauge"]["Text"] = "0.2"
        data["Wires"]["UID1"]["Number"]["Hidden"] = True
        rc, report = self.run_check(data, baseline=initial, plan={"UID1": {"Comment": "唤醒", "Gauge": "26AWG"}})
        self.assertEqual(rc, 1)
        self.assertTrue({"wire_field_mismatch", "excluded_wire_changed", "baseline_changed",
                         "gauge_missing_unit", "visibility_changed"} <= {i["issue"] for i in report["issues"]})

    def test_missing_readback_is_indeterminate(self):
        data = sample()
        del data["Wires"]["UID1"]["Gauge"]["Right"]
        rc, report = self.run_check(data)
        self.assertEqual(rc, 2)
        self.assertIn("Gauge geometry", report["reason"])

    def test_manually_placed_number_does_not_inherit_gauge_follow(self):
        before = sample()
        wire = before["Wires"]["UID1"]
        wire["NumberManaged"] = False
        wire["Number"]["Orientation"] = 2
        self.assertEqual(self.run_check(before, baseline=before)[0], 0)
        after = copy.deepcopy(before)
        after["Wires"]["UID1"]["Number"]["X"] += 1
        rc, report = self.run_check(after, baseline=before)
        self.assertEqual(rc, 1)
        self.assertIn("manual_label_moved", [i["issue"] for i in report["issues"]])

    def test_manual_number_does_not_disable_automatic_gauge_check(self):
        data = sample()
        row = data["Wires"]["UID1"]
        row.update(NumberManaged=False, GaugeManaged=True)
        row["Number"]["Orientation"] = 2
        baseline = copy.deepcopy(data)
        row["Gauge"]["Orientation"] = 2
        rc, report = self.run_check(data, baseline=baseline)
        self.assertEqual(rc, 1)
        self.assertEqual(report["issues"][0]["field"], "Gauge")
        row["Gauge"].update(Orientation=0, Hidden=True)
        rc, report = self.run_check(data)
        self.assertEqual(rc, 1)
        self.assertEqual(report["issues"][0]["issue"], "follow_label_hidden")
        row.update(NumberManaged=True, GaugeManaged=False)
        self.assertEqual(self.run_check(data)[1]["issues"][0]["field"], "Number")


if __name__ == "__main__":
    unittest.main()
