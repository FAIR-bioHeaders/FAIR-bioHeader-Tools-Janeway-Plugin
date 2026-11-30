from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from fair_bioheaders_janeway.adapter import (
    WorkerExecutionError,
    build_request,
    evaluate_run,
    run_worker_subprocess,
    verify_request,
)
from fair_bioheaders_janeway.contract import CONTRACT_VERSION, ObjectIdentity, VerificationResult
from fair_bioheaders_janeway.worker import _run_verification

# conftest helpers
import sys
from pathlib import Path as _P
sys.path.insert(0, str(_P(__file__).resolve().parent))
from conftest import make_valid_fhr_fasta

pytestmark = pytest.mark.integration


def _make_valid_fhr(path: Path, *, genome: str = "Testus synthetica") -> Path:
    return make_valid_fhr_fasta(path, genome=genome)


def _write_fake_worker(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
    return path


def test_p1_report_must_bind_to_captured_bytes_a_b_a(tmp_path, monkeypatch):
    """P1: report identity must match request; A->B->A swap must not produce PASS."""
    a = _make_valid_fhr(tmp_path / "a.fhr.fasta", genome="Testus alpha")
    b = _make_valid_fhr(tmp_path / "b.fhr.fasta", genome="Testus beta")
    req = build_request(
        surface="journal",
        request_id="req-ab",
        source_path=a,
        source_object_id="obj-a",
        source_revision_id="rev-a",
    )

    from bioheaders.npp_report import build_report as real_build_report

    a_bytes = a.read_bytes()

    def swapped_build_report(path):
        # Swap A to B bytes only during report capture, then restore A.
        b_bytes = b.read_bytes()
        a.write_bytes(b_bytes)
        try:
            return real_build_report(path)
        finally:
            a.write_bytes(a_bytes)

    monkeypatch.setattr("bioheaders.npp_report.build_report", swapped_build_report)
    result = _run_verification(req)
    assert result.overall == "fail"
    assert result.stale is True
    assert any("report identity does not match request" in e for e in result.errors)
    # Must not be accepted by adapter boundary.
    run = type("R", (), {})()
    # build a minimal WorkerRun-like object via evaluate path: easier to use real evaluate by constructing WorkerRun
    from fair_bioheaders_janeway.adapter import WorkerRun
    wr = WorkerRun(request=req, result=result, returncode=0, stdout=b"", stderr=b"", timed_out=False, stdout_truncated=False, stderr_truncated=False)
    with pytest.raises(WorkerExecutionError) as ei:
        evaluate_run(wr)
    assert ei.value.kind == "stale"


def test_p1_unstable_report_rejected(tmp_path, monkeypatch):
    req_path = _make_valid_fhr(tmp_path / "v.fhr.fasta")
    req = build_request(surface="journal", request_id="req-u", source_path=req_path, source_object_id="o", source_revision_id="r")

    from bioheaders.npp_report import build_report as real_build_report

    def unstable(path):
        report = real_build_report(path)
        # simulate unstable capture
        report = dict(report)
        report["input"] = dict(report.get("input", {}))
        report["input"]["stable_during_report"] = False
        return report

    monkeypatch.setattr("bioheaders.npp_report.build_report", unstable)
    result = _run_verification(req)
    assert result.overall == "fail"
    assert result.stale is True
    assert any("not stable" in e for e in result.errors)


def _make_result(req, *, layers, overall="pass", stale=False, errors=None):
    from fair_bioheaders_janeway.contract import ObservedIdentity, LayerResult
    obs = ObservedIdentity(sha256=req.source.sha256, size_bytes=req.source.size_bytes, path=req.source.path)
    ctx_obs = None
    ctx = None
    if req.context is not None:
        ctx = req.context.to_dict()
        ctx_obs = ObservedIdentity(sha256=req.context.sha256, size_bytes=req.context.size_bytes, path=req.context.path)
    return VerificationResult(
        contract_version=CONTRACT_VERSION,
        request_id=req.request_id,
        surface=req.surface,
        source=req.source.to_dict(),
        source_observed=obs,
        context=ctx,
        context_observed=ctx_obs,
        provenance={"engine": {}},
        layers=[LayerResult(**l) if isinstance(l, dict) else l for l in layers],
        overall=overall,
        stale=stale,
        errors=list(errors or []),
    )


def _base_layers(integrity_status="pass", integrity_detail="pass"):
    return [
        {"name": "source_identity", "status": "pass", "detail": "ok"},
        {"name": "schema", "status": "pass", "detail": "valid"},
        {"name": "integrity", "status": integrity_status, "detail": integrity_detail},
        {"name": "parent_links", "status": "not-run", "detail": "not requested"},
        {"name": "projection", "status": "unsupported", "detail": "out of scope"},
        {"name": "biology", "status": "not-run", "detail": "out of scope"},
    ]


def test_p2_contradictory_pass_with_failed_integrity_rejected(valid_fhr, tmp_path):
    req = build_request(surface="journal", request_id="req-c", source_path=valid_fhr, source_object_id="o", source_revision_id="r")
    result = _make_result(req, layers=_base_layers(integrity_status="fail", integrity_detail="fail"), overall="pass")
    from fair_bioheaders_janeway.adapter import WorkerRun
    run = WorkerRun(request=req, result=result, returncode=0, stdout=b"", stderr=b"", timed_out=False, stdout_truncated=False, stderr_truncated=False)
    with pytest.raises(WorkerExecutionError) as ei:
        evaluate_run(run)
    assert ei.value.kind == "malformed-result"


def test_p2_contradictory_pass_with_empty_layers_rejected(valid_fhr):
    req = build_request(surface="journal", request_id="req-e", source_path=valid_fhr, source_object_id="o", source_revision_id="r")
    result = _make_result(req, layers=[], overall="pass")
    from fair_bioheaders_janeway.adapter import WorkerRun
    run = WorkerRun(request=req, result=result, returncode=0, stdout=b"", stderr=b"", timed_out=False, stdout_truncated=False, stderr_truncated=False)
    with pytest.raises(WorkerExecutionError) as ei:
        evaluate_run(run)
    assert ei.value.kind == "malformed-result"


def test_p2_fast_exit_stdout_overrun_rejected(valid_fhr, tmp_path):
    # Worker exceeds stdout limit and exits quickly with a valid result.
    worker = _write_fake_worker(
        tmp_path / "fast_over.py",
        textwrap.dedent("""
            #!/usr/bin/env python3
            import json, sys, pathlib
            args = sys.argv[1:]
            req_path = pathlib.Path(args[args.index('--request')+1])
            out = pathlib.Path(args[args.index('--output')+1])
            req = json.loads(req_path.read_text())
            sys.stdout.write('x' * 1024)
            sys.stdout.flush()
            # Build a contract-valid result matching request identity.
            src = req['source']
            result = {
              'contract_version': req['contract_version'],
              'request_id': req['request_id'],
              'surface': req['surface'],
              'source': src,
              'source_observed': {'sha256': src['sha256'], 'size_bytes': src['size_bytes'], 'path': src['path']},
              'context': req.get('context'),
              'context_observed': ({'sha256': req['context']['sha256'], 'size_bytes': req['context']['size_bytes'], 'path': req['context']['path']} if req.get('context') else None),
              'provenance': {},
              'layers': [
                {'name':'source_identity','status':'pass','detail':'ok'},
                {'name':'schema','status':'pass','detail':'ok'},
                {'name':'integrity','status':'pass','detail':'ok'},
                {'name':'parent_links','status':'not-run','detail':'ok'},
                {'name':'projection','status':'unsupported','detail':'ok'},
                {'name':'biology','status':'not-run','detail':'ok'},
              ],
              'overall': 'pass',
              'stale': False,
              'errors': [],
            }
            out.write_text(json.dumps(result))
            sys.exit(0)
            """
        .lstrip('\n')),
    )
    req = build_request(surface="journal", request_id="req-fast", source_path=valid_fhr, source_object_id="o", source_revision_id="r")
    run = run_worker_subprocess(req, worker_python=str(worker), timeout_s=30, max_stdout_bytes=8)
    assert run.stdout_truncated is True
    with pytest.raises(WorkerExecutionError) as ei:
        evaluate_run(run)
    assert ei.value.kind in {"malformed-result", "worker-exit"}


@pytest.mark.skipif(os.name == "nt", reason="process-group cleanup is POSIX-scoped")
def test_p2_descendant_cleaned_on_normal_exit(valid_fhr, tmp_path):
    marker = tmp_path / "descendant.marker"
    worker = _write_fake_worker(
        tmp_path / "descendant.py",
        textwrap.dedent(f"""
            #!/usr/bin/env python3
            import json, os, sys, pathlib, subprocess, time
            args = sys.argv[1:]
            req_path = pathlib.Path(args[args.index('--request')+1])
            out = pathlib.Path(args[args.index('--output')+1])
            req = json.loads(req_path.read_text())
            # Spawn descendant that would write marker later
            subprocess.Popen([sys.executable, '-c', "import time, pathlib; time.sleep(2); pathlib.Path({str(marker)!r}).write_text('late')"])
            src = req['source']
            result = {{
              'contract_version': req['contract_version'],
              'request_id': req['request_id'],
              'surface': req['surface'],
              'source': src,
              'source_observed': {{'sha256': src['sha256'], 'size_bytes': src['size_bytes'], 'path': src['path']}},
              'context': req.get('context'),
              'context_observed': ({{'sha256': req['context']['sha256'], 'size_bytes': req['context']['size_bytes'], 'path': req['context']['path']}} if req.get('context') else None),
              'provenance': {{}},
              'layers': [
                {{'name':'source_identity','status':'pass','detail':'ok'}},
                {{'name':'schema','status':'pass','detail':'ok'}},
                {{'name':'integrity','status':'pass','detail':'ok'}},
                {{'name':'parent_links','status':'not-run','detail':'ok'}},
                {{'name':'projection','status':'unsupported','detail':'ok'}},
                {{'name':'biology','status':'not-run','detail':'ok'}},
              ],
              'overall': 'pass',
              'stale': False,
              'errors': [],
            }}
            out.write_text(json.dumps(result))
            sys.exit(0)
            """
        .lstrip('\n')),
    )
    req = build_request(surface="journal", request_id="req-desc", source_path=valid_fhr, source_object_id="o", source_revision_id="r")
    run = run_worker_subprocess(req, worker_python=str(worker), timeout_s=30)
    # May be accepted or rejected by other checks; key is descendant cleaned up.
    time.sleep(3)
    assert not marker.exists(), "descendant should have been killed with process group"


@pytest.mark.skipif(os.name == "nt", reason="process-group cleanup is POSIX-scoped")
def test_p2_descendant_cleaned_on_timeout(valid_fhr, tmp_path):
    marker = tmp_path / "descendant-timeout.marker"
    worker = _write_fake_worker(
        tmp_path / "descendant_timeout.py",
        textwrap.dedent(f"""
            #!/usr/bin/env python3
            import subprocess, sys, time, pathlib
            subprocess.Popen([sys.executable, '-c', "import time, pathlib; time.sleep(3); pathlib.Path({str(marker)!r}).write_text('late')"])
            time.sleep(60)
            """
        .lstrip('\n')),
    )
    req = build_request(surface="journal", request_id="req-desc-t", source_path=valid_fhr, source_object_id="o", source_revision_id="r")
    run = run_worker_subprocess(req, worker_python=str(worker), timeout_s=1)
    assert run.timed_out is True
    time.sleep(4)
    assert not marker.exists(), "descendant should have been killed on timeout"
