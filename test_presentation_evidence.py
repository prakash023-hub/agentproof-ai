import copy
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from caption_contrast import luminance


PROJECT = Path(__file__).resolve().parent


class PresentationEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.review = json.loads(
            (PROJECT / "late_review_with_layout.json").read_text(
                encoding="utf-8"
            )
        )
        self.contrast = json.loads(
            (PROJECT / "late_contrast.json").read_text(
                encoding="utf-8"
            )
        )

    def attach(self, contrast):
        with TemporaryDirectory(prefix="ccn-presentation-test-") as folder:
            root = Path(folder)
            review_path = root / "review.json"
            contrast_path = root / "contrast.json"
            output = root / "output.json"

            review_path.write_text(
                json.dumps(self.review), encoding="utf-8"
            )
            contrast_path.write_text(
                json.dumps(contrast), encoding="utf-8"
            )

            result = subprocess.run(
                [
                    sys.executable,
                    str(PROJECT / "attach_contrast.py"),
                    str(review_path),
                    str(contrast_path),
                    str(output),
                ],
                capture_output=True,
                text=True,
                timeout=30,
            )

            report = (
                json.loads(output.read_text(encoding="utf-8"))
                if output.exists()
                else None
            )
            return result, report

    def test_valid_attachment(self):
        result, report = self.attach(self.contrast)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIsNotNone(report)
        self.assertEqual(report["status"], "needs_review")
        self.assertEqual(report["contrast_evidence"], self.contrast)

        findings = [
            item for item in report["findings"]
            if item["check"] == "caption_contrast"
        ]
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["result"], "needs_review")

    def test_mismatched_frame_rejected(self):
        changed = copy.deepcopy(self.contrast)
        changed["frame_sha256"] = (
            "0" * 64
            if changed["frame_sha256"] != "0" * 64
            else "1" * 64
        )

        result, report = self.attach(changed)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("disagree on frame_sha256", result.stderr)
        self.assertIsNone(report)

    def test_mismatched_source_rejected(self):
        changed = copy.deepcopy(self.contrast)
        changed["source_sha256"] = (
            "0" * 64
            if changed["source_sha256"] != "0" * 64
            else "1" * 64
        )

        result, report = self.attach(changed)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("disagree on source_sha256", result.stderr)
        self.assertIsNone(report)

    def test_invalid_contrast_rejected(self):
        changed = copy.deepcopy(self.contrast)
        changed["estimated_contrast_ratio"] = 25

        result, report = self.attach(changed)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Invalid contrast ratio", result.stderr)
        self.assertIsNone(report)

    def test_luminance_reference_values(self):
        black = luminance((0, 0, 0))
        white = luminance((255, 255, 255))

        self.assertAlmostEqual(black, 0)
        self.assertAlmostEqual(white, 1)
        self.assertAlmostEqual(
            (white + 0.05) / (black + 0.05), 21
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)