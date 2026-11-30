# MPL-2.0
from __future__ import annotations

import pytest

pytestmark = pytest.mark.integration

import json
import os
import stat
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
    normalized_request_pair,
    run_worker_subprocess,
    verify_request,
)
from fair_bioheaders_janeway.contract import CONTRACT_VERSION


def _write_fake_worker(path: Path, body: str) -> Path:
    """Create a fake worker executable.

    The adapter invokes: [worker_python, -m, fair_bioheaders_janeway.worker, --request, ..., --output, ...]
    We create a shell wrapper that execs the venv python with a script that
    ignores the injected -m module args and behaves as specified.
    """
    py_script = path.with_suffix(".impl.py")
    py_script.write_text(body, encoding="utf-8")
    wrapper = textwrap.dedent(f"""\
        #!/bin/sh
        exec {sys.executable!s} {str(py_script)!s} "$@"
    """)
    path.write_text(wrapper, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


def test_valid_fhr_passes(valid_fhr):
    req = build_request(
        surface="journal",
        request_id="req-valid",
        source_path=valid_fhr,
        source_object_id="obj1",
        source_revision_id="rev1",
    )
    result = verify_request(req, timeout_s=120)
    assert result.overall == "pass"
    assert not result.stale
    assert result.source["sha256"] == req.source.sha256
    by_name = {l.name: l for l in result.layers}
    assert by_name["schema"].status == "pass"
    assert by_name["integrity"].status == "pass"
    assert by_name["projection"].status == "unsupported"
    assert by_name["source_identity"].status == "pass"


def test_integrity_failure_reported(bad_integrity_fhr):
    req = build_request(
        surface="journal",
        request_id="req-bad",
        source_path=bad_integrity_fhr,
        source_object_id="obj1",
        source_revision_id="rev1",
    )
    result = verify_request(req, timeout_s=120)
    assert result.overall == "fail"
    by_name = {l.name: l for l in result.layers}
    assert by_name["integrity"].status == "fail"
    assert by_name["schema"].status in {"pass", "fail"}  # schema may still parse; integrity fails


def test_journal_preprint_contract_parity(valid_fhr):
    pair = normalized_request_pair(
        request_id_prefix="pair",
        source_path=valid_fhr,
        source_object_id="obj1",
        source_revision_id="rev1",
    )
    assert set(pair.keys()) == {"journal", "preprint"}
    results = {k: verify_request(v, timeout_s=120) for k, v in pair.items()}
    assert results["journal"].overall == results["preprint"].overall == "pass"
    # Normalized core verification should be equivalent aside from surface/request_id.
    j_layers = [(l.name, l.status) for l in results["journal"].layers]
    p_layers = [(l.name, l.status) for l in results["preprint"].layers]
    assert j_layers == p_layers
    assert results["journal"].source["sha256"] == results["preprint"].source["sha256"]
    assert results["journal"].provenance.get("fair_bioheaders_version") == results["preprint"].provenance.get("fair_bioheaders_version")


def test_stale_source_rejected_after_capture(valid_fhr, tmp_path):
    # Copy so we can mutate.
    src = tmp_path / "captured.fhr.fasta"
    src.write_bytes(valid_fhr.read_bytes())
    req = build_request(
        surface="preprint",
        request_id="req-stale",
        source_path=src,
        source_object_id="obj1",
        source_revision_id="rev1",
    )
    # Replace source bytes after request capture.
    src.write_text(src.read_text(encoding="utf-8").replace("ACGTACGT", "TTTTTTTT"), encoding="utf-8")
    with pytest.raises(WorkerExecutionError) as ei:
        verify_request(req, timeout_s=120)
    assert ei.value.kind in {"stale", "worker-exit", "malformed-result"}
    # The worker should detect stale and return a fail/stale result; adapter rejects it.
    # Either stale or worker-exit depending on how adapter classifies - but must be rejected.
    assert ei.value.kind in {"stale", "worker-exit"}


def test_stale_context_rejected(valid_fhr, tmp_path):
    ctx = tmp_path / "ctx.json"
    ctx.write_text('{"a":1}', encoding="utf-8")
    req = build_request(
        surface="journal",
        request_id="req-ctx-stale",
        source_path=valid_fhr,
        source_object_id="obj1",
        source_revision_id="rev1",
        context_path=ctx,
        context_object_id="ctx1",
        context_revision_id="ctxrev1",
    )
    ctx.write_text('{"a":2}', encoding="utf-8")
    with pytest.raises(WorkerExecutionError) as ei:
        verify_request(req, timeout_s=120)
    assert ei.value.kind == "stale"


def test_timeout_and_child_cleanup(valid_fhr, tmp_path):
    sleeper = _write_fake_worker(
        tmp_path / "sleepy.py",
        textwrap.dedent(
            """
            #!/usr/bin/env python3
            import time, sys
            time.sleep(60)
            sys.exit(0)
            """
        ),
    )
    req = build_request(
        surface="journal",
        request_id="req-timeout",
        source_path=valid_fhr,
        source_object_id="obj1",
        source_revision_id="rev1",
    )
    start = time.time()
    run = run_worker_subprocess(req, worker_python=str(sleeper), timeout_s=1)
    elapsed = time.time() - start
    assert run.timed_out is True
    assert elapsed < 30
    with pytest.raises(WorkerExecutionError) as ei:
        evaluate_run(run)
    assert ei.value.kind == "timeout"


def test_malformed_worker_output(valid_fhr, tmp_path):
    bad = _write_fake_worker(
        tmp_path / "bad.py",
        textwrap.dedent(
            """
            #!/usr/bin/env python3
            import sys, pathlib
            args = sys.argv[1:]
            out = pathlib.Path(args[args.index('--output')+1])
            out.write_text('not json', encoding='utf-8')
            sys.exit(0)
            """
        ),
    )
    req = build_request(surface="journal", request_id="req-badout", source_path=valid_fhr, source_object_id="o", source_revision_id="r")
    run = run_worker_subprocess(req, worker_python=str(bad), timeout_s=30)
    with pytest.raises(WorkerExecutionError) as ei:
        evaluate_run(run)
    assert ei.value.kind == "malformed-result"


def test_truncated_oversized_worker_output(valid_fhr, tmp_path):
    big = _write_fake_worker(
        tmp_path / "big.py",
        textwrap.dedent(
            """
            #!/usr/bin/env python3
            import sys, pathlib, json
            args = sys.argv[1:]
            out = pathlib.Path(args[args.index('--output')+1])
            # Write a very large but syntactically incomplete/huge JSON-ish payload
            out.write_text('{"a":"' + ('x' * (3 * 1024 * 1024)) , encoding='utf-8')
            sys.exit(0)
            """
        ),
    )
    req = build_request(surface="journal", request_id="req-big", source_path=valid_fhr, source_object_id="o", source_revision_id="r")
    run = run_worker_subprocess(req, worker_python=str(big), timeout_s=30)
    with pytest.raises(WorkerExecutionError) as ei:
        evaluate_run(run)
    # Adapter may kill on output limit during execution (worker-exit) or reject malformed result.
    assert ei.value.kind in {"malformed-result", "worker-exit"}


def test_unavailable_runtime_real_worker(valid_fhr, tmp_path):
    # Shadow bioheaders so the real worker cannot import it. The worker should
    # return a well-formed error result (exit 0) with runtime error layer.
    shadow = tmp_path / "shadow"
    (shadow / "bioheaders").mkdir(parents=True)
    (shadow / "bioheaders" / "__init__.py").write_text("raise ImportError('shadowed bioheaders')\n", encoding="utf-8")
    req = build_request(surface="journal", request_id="req-unavail", source_path=valid_fhr, source_object_id="o", source_revision_id="r")
    env = os.environ.copy()
    src = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = str(shadow) + os.pathsep + src + os.pathsep + env.get("PYTHONPATH", "")
    run = run_worker_subprocess(req, timeout_s=60, env=env)
    # Worker should produce a result (exit 0) reporting unavailable runtime, or exit nonzero.
    if run.returncode == 0 and run.result is not None:
        assert run.result.overall == "error"
        names = [l.name for l in run.result.layers]
        assert "runtime" in names or "verification" in names or "source_identity" in names
    else:
        with pytest.raises(WorkerExecutionError):
            evaluate_run(run)


def test_incompatible_rust_engine(valid_fhr, tmp_path):
    # Shadow fair_bioheaders_tools so rust engine cannot be selected, but keep bioheaders.
    shadow = tmp_path / "shadow2"
    (shadow / "fair_bioheaders_tools").mkdir(parents=True)
    (shadow / "fair_bioheaders_tools" / "__init__.py").write_text("raise ImportError('shadowed engine')\n", encoding="utf-8")
    req = build_request(
        surface="journal", request_id="req-noengine", source_path=valid_fhr,
        source_object_id="o", source_revision_id="r", require_rust_engine=True,
    )
    env = os.environ.copy()
    src = str(Path(__file__).resolve().parents[1] / "src")
    # Put shadow before site-packages but after src; need to also shadow bioheaders._engine? easier to shadow the tools package.
    env["PYTHONPATH"] = str(shadow) + os.pathsep + src + os.pathsep + env.get("PYTHONPATH", "")
    run = run_worker_subprocess(req, timeout_s=60, env=env)
    if run.returncode == 0 and run.result is not None:
        assert run.result.overall == "error"
        assert any("rust engine required" in e for e in run.result.errors) or any(l.status == "error" for l in run.result.layers)
    else:
        with pytest.raises(WorkerExecutionError):
            evaluate_run(run)


def test_hostile_filename(valid_fhr, tmp_path):
    weird_dir = tmp_path / "weird;name$`quote"
    weird_dir.mkdir()
    src = weird_dir / "file name;semi&.fhr.fasta"
    src.write_bytes(valid_fhr.read_bytes())
    req = build_request(
        surface="journal",
        request_id="req-hostile",
        source_path=src,
        source_object_id="obj;1",
        source_revision_id="rev`1",
    )
    result = verify_request(req, timeout_s=120)
    assert result.overall == "pass"
    assert result.source_observed.path == str(src)


def test_temp_file_isolation(valid_fhr, tmp_path):
    req = build_request(
        surface="preprint",
        request_id="req-tmp",
        source_path=valid_fhr,
        source_object_id="o",
        source_revision_id="r",
    )
    run = run_worker_subprocess(req, timeout_s=120)
    # Adapter uses a TemporaryDirectory and should clean it up.
    # We can't see the exact dir, but we can assert no leaked fbH-jw-* dirs in /tmp from this run by checking behavior indirectly:
    # result exists in run object, and running evaluate does not depend on temp dir.
    result = evaluate_run(run)
    assert result.overall == "pass"
    # Ensure run has bounded captured outputs (bytes, not files)
    assert isinstance(run.stdout, bytes)
    assert isinstance(run.stderr, bytes)


def test_output_limit_enforced_during_execution(valid_fhr, tmp_path):
    # Regression: adapter must bound stdout/stderr/result during execution, not only after completion.
    noisy = _write_fake_worker(
        tmp_path / "noisy.py",
        textwrap.dedent(
            """
            #!/usr/bin/env python3
            import sys, time
            while True:
                sys.stdout.write('x' * 65536)
                sys.stdout.flush()
                time.sleep(0.01)
            """
        ),
    )
    req = build_request(surface="journal", request_id="req-noisy", source_path=valid_fhr, source_object_id="o", source_revision_id="r")
    start = time.time()
    run = run_worker_subprocess(req, worker_python=str(noisy), timeout_s=30, max_stdout_bytes=64 * 1024)
    elapsed = time.time() - start
    assert elapsed < 30
    assert run.stdout_truncated is True
    with pytest.raises(WorkerExecutionError) as ei:
        evaluate_run(run)
    assert ei.value.kind in {"worker-exit", "timeout", "malformed-result"}
