"""Lightweight release-harness checks; never invoke the full harness recursively."""
import argparse
import json
from pathlib import Path
import sys
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import verify_release as vr


def test_scrubber_removes_nested_generated_and_named_secrets():
    value = {'log': ['Bearer generated-secret', 'api_key=another-secret token:third-secret'], 'count': 3}
    scrubbed = vr.scrub_output(value, ['generated-secret'])
    serialized = json.dumps(scrubbed)
    assert 'generated-secret' not in serialized
    assert 'another-secret' not in serialized
    assert 'third-secret' not in serialized
    assert scrubbed['count'] == 3


def test_junit_counts_and_zero_collection_rejected(tmp_path):
    report = tmp_path / 'results.xml'
    report.write_text('<testsuites><testsuite tests="5" failures="1" errors="1" skipped="1"/></testsuites>')
    assert vr.parse_pytest_report(report) == {'tests': 5, 'failures': 1, 'errors': 1, 'skipped': 1, 'passed': 2}
    report.write_text('<testsuites><testsuite tests="0"/></testsuites>')
    with pytest.raises(AssertionError, match='zero tests'):
        vr.parse_pytest_report(report)


def test_report_survives_sandbox_cleanup_and_redacts_token(tmp_path):
    registry = [vr.CheckSpec('check', 'test', 'cli', True, 'unit')]
    args = argparse.Namespace(report_dir=str(tmp_path / 'reports'))
    with vr.build_sandbox() as sandbox:
        sandbox_path = sandbox.root
        result = vr.CheckResult('check', 'test', 'cli', True, 'pass', 'unit', 0, None, None, {'token': sandbox.token})
        report = vr.write_release_report(args, registry, [result], {}, [sandbox.token], vr.time.monotonic())
        assert sandbox.token not in report.read_text()
    assert not sandbox_path.exists()
    assert json.loads(report.read_text())['status'] == 'pass'
    assert report.with_suffix('.md').exists()


def test_report_fails_for_missing_required_check(tmp_path):
    registry = [vr.CheckSpec('required', 'test', 'cli', True, 'unit')]
    args = argparse.Namespace(report_dir=str(tmp_path))
    report = vr.write_release_report(args, registry, [], {}, [], vr.time.monotonic())
    assert json.loads(report.read_text())['status'] == 'fail'


def test_optional_executed_failure_is_not_success(monkeypatch):
    registry = vr.build_registry()
    results = [vr.CheckResult(s.id, s.title, s.layer, s.required, 'pass', s.interface, 0, None, None) for s in registry]
    results[-1].outcome = 'fail'
    results[-1].blocking_reason = 'browser assertion failed'
    monkeypatch.setattr(vr, 'run_checks', lambda *a: results)
    assert vr.main([]) == vr.EXIT_CHECK_FAILURE
