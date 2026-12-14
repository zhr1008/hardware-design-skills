"""Check local path boundaries and the wrapper's reported plan."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROUTER = Path(__file__).resolve().parents[1] / "skills" / "hardware" / "scripts" / "hardware_tool.py"


class HardwareToolRouting(unittest.TestCase):
    def test_wiring_readers_are_separate_l0_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            before, diagram, labels, expected = (root / x for x in ("old.WirDoc", "new.WirDoc", "labels.json", "expected.json"))
            for path in (before, diagram, labels, expected):
                path.touch()
            native = self.plan("ad-saved", diagram, "--baseline", before, "--expected-wires", expected, "--summary")
            self.assertEqual(native.returncode, 0, native.stderr)
            plan = json.loads(native.stdout)
            self.assertEqual(Path(plan["script"]).name, "inspect_saved_wiring.py")
            self.assertEqual(plan["inputs"], list(map(str, (diagram, before, expected))))
            self.assertEqual((plan["level"], plan["outputs"]), ("L0", []))
            visual = self.plan("wiring-label-check", labels, "--expected-wires", expected, "--project-follow-style")
            self.assertEqual(visual.returncode, 0, visual.stderr)
            self.assertEqual(Path(json.loads(visual.stdout)["script"]).name, "check_wiring_labels.py")
            invalid = self.plan("ad-saved", diagram, "--placement")
            self.assertEqual(invalid.returncode, 2)

    def test_formal_evidence_flag_reaches_only_the_three_matching_checkers(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "input.json"
            measurements = Path(directory) / "measurements.csv"
            source.write_text("{}", encoding="utf-8")
            measurements.write_text("test_id,value\n", encoding="utf-8")
            for name, extras in (
                ("release-check", []), ("kicad-report-check", ["--kind", "drc"]),
                ("bench-check", ["--measurements", measurements]),
            ):
                with self.subTest(name=name):
                    result = self.plan(name, source, "--formal", *extras)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    plan = json.loads(result.stdout)
                    self.assertEqual(plan["level"], "L0")
                    self.assertEqual(plan["parameters"].count("--formal"), 1)
                    if name == "release-check":
                        self.assertIn("--confine-to-manifest-dir", plan["parameters"])

    def plan(self, *arguments):
        return subprocess.run(
            [sys.executable, "-X", "utf8", str(ROUTER), "--plan", *map(str, arguments)],
            capture_output=True, text=True, encoding="utf-8", check=False,
        )

    def test_linked_parent_cannot_hide_input_or_output_path(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            actual = root / "real"
            actual.mkdir()
            link = root / "alias"
            if os.name == "nt":
                from _winapi import CreateJunction

                CreateJunction(str(actual), str(link))
            else:
                link.symlink_to(actual, target_is_directory=True)
            source = actual / "parts.csv"
            source.write_text("MPN\nExample\n", encoding="utf-8")

            read = self.plan("sourcing-lock-check", link / source.name)
            write = self.plan("bom-archive", source, "--output", link / "archive.csv")
            for result in (read, write):
                self.assertEqual(result.returncode, 2)
                self.assertIn("符号链接或 Windows 重解析点", result.stderr)
                self.assertEqual(result.stdout, "")
            self.assertFalse((actual / "archive.csv").exists())

    @unittest.skipUnless(os.name == "nt", "Windows UNC boundary")
    def test_unc_is_rejected_before_path_access(self):
        unc = "\\" * 2 + "hardware-routing.invalid" + "\\" + "share" + "\\" + "parts.csv"
        result = self.plan("sourcing-lock-check", unc)
        self.assertEqual(result.returncode, 2)
        self.assertIn("网络盘或 UNC", result.stderr)

    def test_normal_plan_reports_scope_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            bom, cpl = root / "BOM.csv", root / "CPL.csv"
            for file in (bom, cpl):
                file.write_text("", encoding="utf-8")
            result = self.plan("assembly-check", bom, "--cpl", cpl, "--exclude", "R2,R3")
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(report["level"], "L0")
            self.assertEqual(report["inputs"], [str(bom), str(cpl)])
            self.assertEqual(report["outputs"], [])
            self.assertIn("--exclude=R2,R3", report["parameters"])

            output = root / "derived" / "archive.csv"
            result = self.plan("bom-archive", bom, "--output", output)
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(report["level"], "L2")
            self.assertEqual(report["outputs"], [str(output)])
            self.assertFalse(output.parent.exists())

    def test_native_runners_report_isolated_l2_output_without_launching(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            for command, name in (("kicad-native-check", "test.kicad_pcb"), ("spice-run", "test.json")):
                with self.subTest(command=command):
                    source = root / name
                    source.write_text("", encoding="utf-8")
                    output = root / command
                    result = self.plan(command, source, "--output-dir", output, "--timeout", 5)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    plan = json.loads(result.stdout)
                    self.assertEqual(plan["level"], "L2")
                    self.assertEqual(plan["outputs"], [str(output)])
                    self.assertEqual(plan["inputs"], [str(source)])
                    self.assertFalse(output.exists())
                    output.mkdir()
                    self.assertEqual(self.plan(command, source, "--output-dir", output).returncode, 2)

    def test_archive_boundaries_and_link_only_outputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            source = root / "source.csv"
            source.write_text("制造商型号,类别\nEXAMPLE,标准紧固件\n", encoding="utf-8")
            categories = root / "categories.json"
            categories.write_text("{}", encoding="utf-8")
            output = root / "archive_含PCB.csv"
            plan = self.plan("bom-archive", source, "--output", output,
                             "--profile", "bom-import", "--category-evidence", categories)
            self.assertEqual(plan.returncode, 0, plan.stderr)
            archive = json.loads(plan.stdout)
            self.assertIn("--profile=bom-import", archive["parameters"])
            self.assertIn(str(categories), archive["inputs"])
            self.assertEqual(archive["outputs"], [str(output)])

            data = root / "link.json"
            url = "https://item.szlcsc.com/123456.html"
            data.write_text(json.dumps({"product_url": url}), encoding="utf-8")
            stem = root / "link"
            plan = self.plan("selection-export", data, "--link-only", "--output", stem)
            self.assertEqual(plan.returncode, 0, plan.stderr)
            self.assertEqual(json.loads(plan.stdout)["outputs"], [str(stem.with_suffix(".txt"))])
            result = subprocess.run(
                [sys.executable, "-X", "utf8", str(ROUTER), "selection-export",
                 str(data), "--link-only", "--output", str(stem)],
                capture_output=True, text=True, encoding="utf-8", check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(stem.with_suffix(".txt").read_text(encoding="utf-8"), url + "\n")
            self.assertFalse(stem.with_suffix(".html").exists())
            self.assertFalse(stem.with_suffix(".xlsx").exists())


if __name__ == "__main__":
    unittest.main()
