"""Regression checks for the six audit findings. No model downloads required."""
import copy
import hashlib
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from case_validation import validate_case
from evidence_integrity import check_plan_source
from self_audit import audit_report

PROJECT = Path(__file__).resolve().parent


class ReviewCorrectionTests(unittest.TestCase):
    def setUp(self):
        self.review = json.loads((PROJECT / "late_review_complete_v2.json").read_text())

    def test_valid_review(self):
        self.assertEqual(audit_report(self.review)["decision"], "ready_for_human_review")

    def test_changed_coverage(self):
        self.review["comparison"]["estimated_coverage_percent"] = 100
        self.assertEqual(audit_report(self.review)["decision"], "hold")

    def test_negative_speech(self):
        self.review["speech_evidence"]["segments"][0]["start_sec"] = -100
        self.assertEqual(audit_report(self.review)["decision"], "hold")

    def test_invalid_contrast(self):
        self.review["contrast_evidence"]["estimated_contrast_ratio"] = 999
        self.assertEqual(audit_report(self.review)["decision"], "hold")

    def test_changed_finding(self):
        self.review["findings"][1]["evidence"]["estimated_coverage_percent"] = 100
        self.assertEqual(audit_report(self.review)["decision"], "hold")

    def test_invalid_layout(self):
        self.review["layout_evidence"]["bounding_box"]["width"] = 5000
        self.assertEqual(audit_report(self.review)["decision"], "hold")

    def test_invalid_windows(self):
        for windows in ([[12,14],[13,15]], [[16,18],[12,14]]):
            case = copy.deepcopy(self.review["caption_evidence"])
            case["narration_windows"] = windows
            with self.subTest(windows=windows), self.assertRaises(ValueError):
                validate_case(case)

    def test_wrong_source_hash(self):
        with self.assertRaisesRegex(ValueError, "plan hash"):
            check_plan_source({"source_sha256":"0"*64}, PROJECT / "late_text_test.mp4")

    def test_review_plan_requires_hash(self):
        with self.assertRaisesRegex(ValueError, "requires source_sha256"):
            check_plan_source({"review_report_sha256":"0"*64}, PROJECT / "late_text_test.mp4")

    def test_invalid_hash_renderer_creates_no_output(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            plan = json.loads((PROJECT / "repair_plan_example.json").read_text())
            plan.update(source_video=str(PROJECT/"late_text_test.mp4"),source_sha256="0"*64)
            file = root/"plan.json"; file.write_text(json.dumps(plan))
            result = subprocess.run([sys.executable,str(PROJECT/"render_preview.py"),str(file),str(root/"preview.mp4")],capture_output=True,text=True,timeout=30)
            self.assertNotEqual(result.returncode,0)
            self.assertIn("plan hash",result.stderr)
            self.assertFalse((root/"preview.mp4").exists())

    def test_altered_verification_export_rejected(self):
        record = json.loads((PROJECT/"fixtures/legacy_approval_fixture.json").read_text())
        record["verification"]["scope"] = "altered"
        with TemporaryDirectory() as folder:
            root = Path(folder);file=root/"approval.json";file.write_text(json.dumps(record))
            result=subprocess.run([sys.executable,str(PROJECT/"export_approved.py"),str(file),str(root/"bad.zip")],capture_output=True,text=True,timeout=30)
            self.assertNotEqual(result.returncode,0)
            self.assertIn("recorded hash",result.stderr)
            self.assertFalse((root/"bad.zip").exists())


class MediaCorrectionTests(unittest.TestCase):
    def verify(self, video, root, name):
        plan=json.loads((PROJECT/"repair_plan_example.json").read_text())
        plan["source_video"]=str(PROJECT/"late_text_test.mp4")
        file=root/f"{name}.plan.json";file.write_text(json.dumps(plan))
        report=root/f"{name}.report.json"
        result=subprocess.run([sys.executable,str(PROJECT/"verify_preview.py"),str(video),str(file),str(report)],capture_output=True,text=True,timeout=900)
        self.assertTrue(report.exists(),result.stderr)
        return result,json.loads(report.read_text())

    def test_good_and_early_disappearing_caption(self):
        with TemporaryDirectory(prefix="ccn-caption-regression-") as folder:
            root=Path(folder)
            good, report=self.verify(PROJECT/"repair_preview_v3.mp4",root,"good")
            self.assertEqual(good.returncode,0,good.stderr)
            self.assertGreater(len(report["frame_checks"]),3)
            self.assertTrue(report["passed"])
            damaged=root/"early.mp4"
            subprocess.run(["ffmpeg","-v","error","-nostdin","-i",str(PROJECT/"repair_preview_v3.mp4"),"-vf","drawbox=x=0:y=ih-108:w=iw:h=108:color=black:t=fill:enable='gte(t,13.6)*lt(t,14)'","-c:v","libx264","-crf","18","-c:a","copy",str(damaged)],capture_output=True,check=True,timeout=120)
            bad,report=self.verify(damaged,root,"early")
            self.assertEqual(bad.returncode,1,bad.stderr)
            self.assertTrue(any(not c["passed"] for c in report["frame_checks"] if c["second"] >=13.6))

    def test_between_sample_gap_rejected(self):
        with TemporaryDirectory(prefix="ccn-gap-regression-") as folder:
            root=Path(folder);video=root/"gap.mkv";output=root/"case.json"
            subprocess.run([
                "ffmpeg","-v","error","-nostdin","-f","lavfi","-i","color=c=0x101820:s=960x540:r=40:d=16",
                "-f","lavfi","-i","aevalsrc='0.5*sin(2*PI*1000*t)*gte(t,12.25)*lt(t,14.75)':s=48000:d=16",
                "-i",str(PROJECT/"risk_caption.png"),"-filter_complex",
                "[0:v][2:v]overlay=0:400:enable='gte(t,12)*lt(t,13.2)+gte(t,13.4)*lt(t,15)'[v]",
                "-map","[v]","-map","1:a","-c:v","ffv1","-c:a","pcm_s16le",str(video),
            ],capture_output=True,check=True,timeout=120)
            result=subprocess.run([sys.executable,str(PROJECT/"scan_caption.py"),str(video),"May cause dizziness",str(output)],capture_output=True,text=True,timeout=900)
            self.assertEqual(result.returncode,1,result.stderr)
            self.assertIn("gap or uncertain OCR",result.stderr)
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
