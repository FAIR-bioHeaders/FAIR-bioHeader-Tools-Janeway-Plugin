# MPL-2.0
"""Janeway-side adapter for bounded verification worker execution.

This module normalizes journal/preprint requests, executes the worker in a
bounded subprocess, validates the result contract, and rejects stale
completions. It is not a Janeway hook/publication integration.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .contract import (
    CONTRACT_VERSION,
    REQUIRED_LAYER_NAMES,
    ContractError,
    ObjectIdentity,
    VerificationRequest,
    VerificationResult,
)

DEFAULT_TIMEOUT_S = 120.0
MAX_STDOUT_BYTES = 256 * 1024
MAX_STDERR_BYTES = 256 * 1024
MAX_RESULT_FILE_BYTES = 2 * 1024 * 1024


class WorkerExecutionError(RuntimeError):
    """The bounded worker could not produce an acceptable result."""

    def __init__(self, message: str, *, kind: str, detail: dict[str, Any] | None = None):
        super().__init__(message)
        self.kind = kind
        self.detail = detail or {}


@dataclass(frozen=True)
class WorkerRun:
    request: VerificationRequest
    result: VerificationResult | None
    returncode: int | None
    stdout: bytes
    stderr: bytes
    timed_out: bool
    stdout_truncated: bool
    stderr_truncated: bool


def _sha256_file(path: Path) -> tuple[str, int]:
    import hashlib

    h = hashlib.sha256()
    size = 0
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
            size += len(chunk)
    return h.hexdigest(), size


def capture_identity(path: str | os.PathLike[str], *, object_id: str, revision_id: str, media_type: str | None = None) -> ObjectIdentity:
    p = Path(path)
    digest, size = _sha256_file(p)
    return ObjectIdentity(
        object_id=object_id,
        revision_id=revision_id,
        sha256=digest,
        size_bytes=size,
        path=str(p),
        media_type=media_type,
    )


def build_request(
    *,
    surface: str,
    request_id: str,
    source_path: str | os.PathLike[str],
    source_object_id: str,
    source_revision_id: str,
    source_media_type: str | None = None,
    context_path: str | os.PathLike[str] | None = None,
    context_object_id: str | None = None,
    context_revision_id: str | None = None,
    context_media_type: str | None = None,
    require_rust_engine: bool = False,
) -> VerificationRequest:
    """Build a normalized request for journal or preprint surfaces.

    The adapter captures byte identity at request-build time. The caller must
    ensure the path refers to the captured revision bytes intended for
    verification.
    """
    if surface not in {"journal", "preprint"}:
        raise ContractError("surface must be 'journal' or 'preprint'")
    source = capture_identity(source_path, object_id=source_object_id, revision_id=source_revision_id, media_type=source_media_type)
    context = None
    if context_path is not None:
        if context_object_id is None or context_revision_id is None:
            raise ContractError("context_object_id and context_revision_id are required when context_path is provided")
        context = capture_identity(context_path, object_id=context_object_id, revision_id=context_revision_id, media_type=context_media_type)
    return VerificationRequest(
        contract_version=CONTRACT_VERSION,
        request_id=request_id,
        surface=surface,  # type: ignore[arg-type]
        source=source,
        context=context,
        require_rust_engine=require_rust_engine,
    )


def _read_bounded(path: Path, limit: int) -> tuple[bytes, bool]:
    with path.open("rb") as fh:
        data = fh.read(limit + 1)
    if len(data) > limit:
        return data[:limit], True
    return data, False


def _kill_process(proc: subprocess.Popen[bytes]) -> None:
    # Kill process group when possible to clean up descendants.
    if os.name != "nt":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except Exception:
            pass
    try:
        proc.kill()
    except Exception:
        pass
    try:
        proc.wait(timeout=5)
    except Exception:
        pass


def run_worker_subprocess(
    request: VerificationRequest,
    *,
    worker_python: str | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    max_stdout_bytes: int = MAX_STDOUT_BYTES,
    max_stderr_bytes: int = MAX_STDERR_BYTES,
    env: Mapping[str, str] | None = None,
) -> WorkerRun:
    """Execute the worker with bounded subprocess controls.

    No shell interpolation is used. stdout/stderr are captured to temp files and
    read with explicit size bounds. On timeout or output/result size overrun the
    child process group is killed.
    """
    if timeout_s <= 0:
        raise ValueError("timeout_s must be positive")
    py = worker_python or sys.executable
    request_obj = request.to_dict()

    with tempfile.TemporaryDirectory(prefix="fbh-jw-") as td:
        tdir = Path(td)
        request_path = tdir / "request.json"
        result_path = tdir / "result.json"
        stdout_path = tdir / "stdout.bin"
        stderr_path = tdir / "stderr.bin"
        request_path.write_text(json.dumps(request_obj, sort_keys=True, separators=(",", ":")), encoding="utf-8")

        cmd = [py, "-m", "fair_bioheaders_janeway.worker", "--request", str(request_path), "--output", str(result_path)]
        child_env = os.environ.copy()
        if env:
            child_env.update(env)

        timed_out = False
        output_limit_exceeded = False
        returncode: int | None = None
        popen_kwargs: dict[str, Any] = {}
        if os.name != "nt":
            popen_kwargs["start_new_session"] = True
            # Defense-in-depth: cap file size the child can create.
            fsize = max_stdout_bytes + max_stderr_bytes + MAX_RESULT_FILE_BYTES + 1024 * 1024
            try:
                import resource
                def _limit():
                    try:
                        resource.setrlimit(resource.RLIMIT_FSIZE, (fsize, fsize))
                    except Exception:
                        pass
                popen_kwargs["preexec_fn"] = _limit
            except Exception:
                pass
        proc: subprocess.Popen[bytes] | None = None
        try:
            with stdout_path.open("wb") as stdout_fh, stderr_path.open("wb") as stderr_fh:
                proc = subprocess.Popen(cmd, stdout=stdout_fh, stderr=stderr_fh, env=child_env, close_fds=True, **popen_kwargs)
                deadline = time.monotonic() + timeout_s
                while True:
                    try:
                        returncode = proc.wait(timeout=0.2)
                        break
                    except subprocess.TimeoutExpired:
                        if time.monotonic() >= deadline:
                            timed_out = True
                            _kill_process(proc)
                            returncode = proc.returncode
                            break
                        # Enforce output/result storage limits during execution.
                        try:
                            so = stdout_path.stat().st_size if stdout_path.exists() else 0
                            se = stderr_path.stat().st_size if stderr_path.exists() else 0
                            sr = result_path.stat().st_size if result_path.exists() else 0
                            if so > max_stdout_bytes or se > max_stderr_bytes or sr > MAX_RESULT_FILE_BYTES:
                                output_limit_exceeded = True
                                _kill_process(proc)
                                returncode = proc.returncode
                                break
                        except Exception:
                            pass
        finally:
            # Always clean up process group after leader exit/exception to prevent
            # orphaned descendants from escaping deadline/output/resource monitoring.
            if proc is not None and os.name != "nt":
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except Exception:
                    pass
            if proc is not None:
                try:
                    proc.wait(timeout=5)
                except Exception:
                    pass

        # Recheck output/result limits on every exit path (fast-exit included).
        try:
            so = stdout_path.stat().st_size if stdout_path.exists() else 0
            se = stderr_path.stat().st_size if stderr_path.exists() else 0
            sr = result_path.stat().st_size if result_path.exists() else 0
            if so > max_stdout_bytes or se > max_stderr_bytes or sr > MAX_RESULT_FILE_BYTES:
                output_limit_exceeded = True
        except Exception:
            pass

        stdout, stdout_trunc = _read_bounded(stdout_path, max_stdout_bytes)
        stderr, stderr_trunc = _read_bounded(stderr_path, max_stderr_bytes)

        result: VerificationResult | None = None
        if not timed_out and not output_limit_exceeded and result_path.exists():
            size = result_path.stat().st_size
            if size <= MAX_RESULT_FILE_BYTES:
                try:
                    raw = json.loads(result_path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict) and raw.get("ok") is False and "error" in raw:
                        result = None
                    else:
                        result = VerificationResult.from_dict(raw)
                except Exception:
                    result = None
        if output_limit_exceeded:
            stderr = (stderr + b"\n[adapter] output/result size limit exceeded").strip()[:max_stderr_bytes]
            stderr_trunc = True

        return WorkerRun(
            request=request,
            result=result,
            returncode=returncode,
            stdout=stdout,
            stderr=stderr,
            timed_out=timed_out,
            stdout_truncated=stdout_trunc or output_limit_exceeded,
            stderr_truncated=stderr_trunc or output_limit_exceeded,
        )


def _assert_current_identity(identity: ObjectIdentity, *, label: str) -> None:
    p = Path(identity.path)
    if not p.exists():
        raise WorkerExecutionError(f"{label} missing at completion: {identity.path}", kind="stale")
    digest, size = _sha256_file(p)
    if digest != identity.sha256 or size != identity.size_bytes:
        raise WorkerExecutionError(
            f"{label} changed after request capture", kind="stale",
            detail={"expected_sha256": identity.sha256, "observed_sha256": digest, "expected_size": identity.size_bytes, "observed_size": size},
        )


def _validate_result_contract(result: VerificationResult) -> None:
    names = [l.name for l in result.layers]
    required = list(REQUIRED_LAYER_NAMES)
    missing = [n for n in required if n not in names]
    dupes = [n for n in sorted(set(names)) if names.count(n) > 1]
    if missing or dupes:
        detail: dict[str, Any] = {"missing": missing, "duplicates": dupes, "layers": names}
        raise WorkerExecutionError(
            "result layer contract invalid: missing or duplicate required layers",
            kind="malformed-result",
            detail=detail,
        )
    # Overall consistency: stale/fail/error/unsupported/not-run must not masquerade as pass.
    statuses = {l.name: l.status for l in result.layers}
    any_bad = any(l.status in {"fail", "error"} for l in result.layers)
    if result.overall == "pass":
        if result.stale or result.errors or any_bad:
            raise WorkerExecutionError(
                "contradictory pass result",
                kind="malformed-result",
                detail={"overall": result.overall, "stale": result.stale, "errors": result.errors, "statuses": statuses},
            )
        if statuses.get("schema") != "pass" or statuses.get("integrity") != "pass" or statuses.get("source_identity") != "pass":
            raise WorkerExecutionError(
                "contradictory pass result: core checks not pass",
                kind="malformed-result",
                detail={"statuses": statuses},
            )
    if result.stale and result.overall == "pass":
        raise WorkerExecutionError("stale result cannot be pass", kind="malformed-result")
    if result.overall not in {"pass", "fail", "error", "unsupported", "not-run"}:
        raise WorkerExecutionError("invalid overall outcome", kind="malformed-result")


def evaluate_run(run: WorkerRun) -> VerificationResult:
    """Validate a worker run and reject stale/malformed/unavailable outcomes."""
    if run.timed_out:
        raise WorkerExecutionError("worker timed out", kind="timeout", detail={"returncode": run.returncode})
    if run.returncode != 0:
        stderr = run.stderr.decode("utf-8", errors="replace")
        raise WorkerExecutionError(
            f"worker exited nonzero ({run.returncode})",
            kind="worker-exit",
            detail={"returncode": run.returncode, "stderr": stderr[:2000], "stdout_truncated": run.stdout_truncated, "stderr_truncated": run.stderr_truncated},
        )
    if run.result is None:
        raise WorkerExecutionError(
            "worker produced malformed or missing result",
            kind="malformed-result",
            detail={"returncode": run.returncode, "stdout_bytes": len(run.stdout), "stderr": run.stderr.decode("utf-8", errors="replace")[:2000]},
        )

    result = run.result
    if result.request_id != run.request.request_id:
        raise WorkerExecutionError("result request_id does not match request", kind="malformed-result")
    if result.surface != run.request.surface:
        raise WorkerExecutionError("result surface does not match request", kind="malformed-result")
    if result.stale:
        raise WorkerExecutionError("worker reported stale result", kind="stale", detail={"errors": result.errors})

    # Adapter-side stale guard: reject if source/context changed since request capture.
    _assert_current_identity(run.request.source, label="source")
    if run.request.context is not None:
        _assert_current_identity(run.request.context, label="context")

    # Ensure result binds to the request source identity.
    src = result.source
    for k in ("object_id", "revision_id", "sha256", "size_bytes", "path"):
        if src.get(k) != getattr(run.request.source, k):
            raise WorkerExecutionError(f"result source.{k} does not match request", kind="stale")
    if result.source_observed is None or result.source_observed.sha256 != run.request.source.sha256 or result.source_observed.size_bytes != run.request.source.size_bytes:
        raise WorkerExecutionError("result observed source identity does not match request", kind="stale")
    if run.request.context is not None:
        if result.context is None:
            raise WorkerExecutionError("result missing context identity", kind="malformed-result")
        for k in ("object_id", "revision_id", "sha256", "size_bytes", "path"):
            if result.context.get(k) != getattr(run.request.context, k):
                raise WorkerExecutionError(f"result context.{k} does not match request", kind="stale")
        if result.context_observed is None or result.context_observed.sha256 != run.request.context.sha256 or result.context_observed.size_bytes != run.request.context.size_bytes:
            raise WorkerExecutionError("result observed context identity does not match request", kind="stale")

    _validate_result_contract(result)
    return result


def verify_request(
    request: VerificationRequest,
    *,
    worker_python: str | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    max_stdout_bytes: int = MAX_STDOUT_BYTES,
    max_stderr_bytes: int = MAX_STDERR_BYTES,
    env: Mapping[str, str] | None = None,
) -> VerificationResult:
    run = run_worker_subprocess(
        request,
        worker_python=worker_python,
        timeout_s=timeout_s,
        max_stdout_bytes=max_stdout_bytes,
        max_stderr_bytes=max_stderr_bytes,
        env=env,
    )
    return evaluate_run(run)


def normalized_request_pair(
    *,
    request_id_prefix: str,
    source_path: str | os.PathLike[str],
    source_object_id: str,
    source_revision_id: str,
    require_rust_engine: bool = False,
) -> dict[str, VerificationRequest]:
    """Build equivalent journal/preprint requests for contract parity tests."""
    common = dict(
        source_path=source_path,
        source_object_id=source_object_id,
        source_revision_id=source_revision_id,
        require_rust_engine=require_rust_engine,
    )
    return {
        "journal": build_request(surface="journal", request_id=f"{request_id_prefix}-journal", **common),
        "preprint": build_request(surface="preprint", request_id=f"{request_id_prefix}-preprint", **common),
    }


# --- Janeway native article integration (article_sidebar) ---------------
def janeway_article_to_routesubmission(article, journal=None, **kw):
    """Adapter (plugin repo): map a Janeway `Article` to my `RouteSubmission`,
    bound to article + journal + immutable captured attachment revision +
    checked digest + verification context.

    Supply the captured `host_revision_id` as `expected_host_revision` when
    applying a worker result. An identical retry on its resulting head is idempotent.

    Binding recorded in `binding`. Article id + journal id; my immutable
    captured attachment + checked sha256 + `host_revision_id`. If Janeway has
    no revision key, fall back to **attachment history + captured digest**
    (documented in `binding['revision_key']`). NOT a silent render of nothing:
    raises if no supported approved embedded FH* source can be bound.
    """
    import hashlib

    from django.conf import settings

    from .routes.enums import CONNECTION_LOCAL, METADATA_EMBEDDED, ROUTE_FORM
    from .routes.models import RouteSubmission
    from .routes.storage import (
        DEFAULT_MAX_BYTES,
        get_attachment_store,
        host_submission_key,
        safe_component,
    )

    journal = journal or getattr(article, "journal", None)
    article_id = str(getattr(article, "pk", None) or getattr(article, "id", ""))
    journal_id = str(getattr(journal, "pk", None) or getattr(journal, "id", "") or "")
    if not journal_id or not article_id:
        raise ValueError("missing Janeway journal or article id; cannot bind revision")

    # Choose the connected FH* carrier: manuscript first, then source_files.
    manuscripts = list(article.manuscript_files.all()) if hasattr(article, "manuscript_files") else []
    sources = list(article.source_files.all()) if hasattr(article, "source_files") else []
    files = manuscripts + sources
    carrier = kw.get("file")
    if carrier is None:
        # prefer an embedded-FHR FASTA
        for f in files:
            name = getattr(f, "original_filename", "") or getattr(f, "name", "") or ""
            if name.lower().endswith((".fasta", ".fa", ".fhr", ".fhr.fasta", ".fna")) or not files:
                carrier = f
                break
        carrier = carrier or (files[0] if files else None)
    if carrier is None:
        raise ValueError("no connected file to bind; cannot render FH* table")

    # Capture to a bounded temporary file while hashing; never materialize an
    # upload in memory before the attachment store can enforce its limit.
    if callable(getattr(carrier, "get_file_path", None)):
        upload_path = carrier.get_file_path(article)
    else:
        upload_path = getattr(carrier, "file", None) or getattr(carrier, "path", None)
    upload_path = str(upload_path or "")
    if not upload_path:
        # Janeway core.File: resolve uuid_filename under MEDIA_ROOT
        uuid_name = getattr(carrier, "uuid_filename", "") or ""
        if uuid_name:
            candidate = os.path.join(getattr(settings, "MEDIA_ROOT", ""), uuid_name)
            if os.path.isfile(candidate):
                upload_path = candidate
            elif os.path.isfile(uuid_name):
                upload_path = uuid_name
    source_filename = getattr(carrier, "original_filename", "") or getattr(carrier, "name", "") or "artifact"
    store = get_attachment_store()
    max_bytes = int(
        getattr(store, "max_bytes", getattr(settings, "FHJ_ATTACHMENT_MAX_BYTES", DEFAULT_MAX_BYTES))
    )
    if max_bytes <= 0:
        raise ValueError("the connected file size limit must be positive")

    stream = None
    close_stream = False
    if upload_path:
        stream = open(upload_path, "rb")
        close_stream = True
    else:
        file_object = getattr(carrier, "file", None)
        if file_object is not None and hasattr(file_object, "read"):
            if hasattr(file_object, "open"):
                file_object.open()
            stream = file_object
    if stream is None:
        raise ValueError("could not read connected file bytes")

    digest = hashlib.sha256()
    size = 0
    capture_path = ""
    try:
        with tempfile.NamedTemporaryFile(suffix=".capture", delete=False) as captured:
            capture_path = captured.name
            while True:
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    raise ValueError("the connected file exceeds the configured size limit")
                digest.update(chunk)
                captured.write(chunk)
        sha256 = digest.hexdigest()
    except Exception:
        if capture_path:
            try:
                os.unlink(capture_path)
            except OSError:
                pass
        raise
    finally:
        if close_stream:
            stream.close()

    surface = kw.get("surface", "journal")
    host_object_id = f"janeway-article-{article_id}"
    key = host_submission_key(surface, host_object_id)
    verification_context = None
    worker_result = kw.get("verification_result")
    if worker_result is not None:
        if not isinstance(worker_result, VerificationResult):
            os.unlink(capture_path)
            raise ValueError("verification_result must be an evaluated worker result")
        observed_source = worker_result.source_observed
        if (
            worker_result.source.get("sha256") != sha256
            or worker_result.source.get("size_bytes") != size
            or observed_source is None
            or observed_source.sha256 != sha256
            or observed_source.size_bytes != size
        ):
            os.unlink(capture_path)
            raise ValueError("verification result does not match the captured article bytes")
        verification_context = {
            "contract_version": worker_result.contract_version,
            "overall": worker_result.overall,
            "provenance": worker_result.provenance,
            "context": worker_result.context,
        }
    revision_key = next(
        (
            str(getattr(article, attr))
            for attr in ("version", "revision", "revision_id", "date_last_modified", "last_modified")
            if getattr(article, attr, None) is not None
        ),
        sha256,
    )
    source_object_id = f"janeway-file-{carrier.pk}"
    source_identity = json.dumps(
        [journal_id, article_id, source_object_id, revision_key, sha256],
        separators=(",", ":"),
    )
    source_prefix = "janeway-source-" + hashlib.sha256(source_identity.encode()).hexdigest() + "-"

    reference = f"janeway-article-{article_id}-{sha256[:16]}"
    try:
        candidate_owner = safe_component(kw.get("owner") or store.new_owner(), "owner")
        from django.db import models, transaction
        with transaction.atomic():
            # Serialize selections even before an article has its first submission.
            if isinstance(article, models.Model):
                type(article)._base_manager.select_for_update().get(pk=article.pk)
            revisions = RouteSubmission.objects.filter(
                journal_id=journal_id, surface=surface, host_object_id=host_object_id,
            )
            current = revisions.select_for_update().order_by("-pk").first()
            same_source = (
                current is not None and current.verification_status != "invalidated"
                and current.source_revision_id.startswith(source_prefix)
            )
            predecessor = current.pk if current is not None else 0
            source_revision = current.source_revision_id if same_source else f"{source_prefix}{predecessor}"
            expected_revision = kw.get("expected_host_revision")
            parent_revision = expected_revision if worker_result is not None else (
                current.host_revision_id if current else ""
            )
            identity = json.dumps([source_revision, verification_context, parent_revision],
                                  sort_keys=True, separators=(",", ":"))
            next_revision = "janeway-rev-" + hashlib.sha256(identity.encode()).hexdigest()
            repeat_receipt = False
            if worker_result is not None:
                if (
                    not same_source or worker_result.stale or worker_result.surface != surface
                    or worker_result.source.get("object_id") != source_object_id
                    or worker_result.source.get("revision_id") != source_revision
                ):
                    raise ValueError("verification receipt belongs to a different or stale source revision")
                if not expected_revision:
                    raise ValueError("expected_host_revision from worker dispatch is required")
                latest_receipt = current.verification_records.order_by("-pk").first()
                repeat_receipt = (
                    current.host_revision_id in (expected_revision, next_revision)
                    and latest_receipt is not None and not latest_receipt.stale
                    and latest_receipt.request_id == worker_result.request_id
                    and latest_receipt.result_json == worker_result.to_dict()
                )
                if expected_revision != current.host_revision_id and not repeat_receipt:
                    raise ValueError("worker dispatch belongs to a superseded context")
                if revisions.exclude(pk=current.pk).filter(
                    source_revision_id=source_revision, verification_context=verification_context,
                    verification_records__request_id=worker_result.request_id,
                ).exists():
                    raise ValueError("verification receipt belongs to a superseded context")

            if same_source and (worker_result is None or current.verification_context == verification_context):
                host_revision_id = current.host_revision_id
            else:
                host_revision_id = next_revision
            submission, created = RouteSubmission.objects.get_or_create(
                surface=surface,
                host_object_id=host_object_id,
                host_revision_id=host_revision_id,
                journal_id=journal_id,
                defaults=dict(
                    route=ROUTE_FORM,
                    metadata_source=METADATA_EMBEDDED,
                    connection_mode=CONNECTION_LOCAL,
                    verification_context=verification_context,
                    attachment_owner=candidate_owner,
                    source_object_id=source_object_id,
                    source_revision_id=source_revision,
                    source_sha256=sha256,
                    source_size_bytes=size,
                    source_attachment_ref=reference,
                    source_media_type="application/octet-stream",
                ),
            )
            owner = safe_component(submission.attachment_owner or candidate_owner, "owner")
            if not submission.attachment_owner:
                submission.attachment_owner = owner
                submission.save(update_fields=["attachment_owner", "updated_at"])
            attachment = store.register(
                owner=owner,
                reference=reference,
                actor_id=kw.get("actor_id", "adapter"),
                submission_key=key,
                upload_path=capture_path,
                filename=source_filename,
            )
            # Only a worker receipt bound to captured revision can establish
            # verification. Persist revision-bound FHVerificationRecord.
            if worker_result is not None and not repeat_receipt:
                from .routes.models import FHVerificationRecord
                wr = worker_result
                src = wr.source or {}
                ctx_obs = wr.context_observed
                ctx_sha = (ctx_obs.sha256 if ctx_obs else "")
                ctx_size = (ctx_obs.size_bytes if ctx_obs else None)
                result_json = wr.to_dict()
                FHVerificationRecord.objects.create(
                    submission=submission,
                    contract_version=wr.contract_version,
                    request_id=wr.request_id,
                    surface=wr.surface,
                    source_sha256=src.get("sha256", sha256),
                    source_size_bytes=src.get("size_bytes", size),
                    context_sha256=ctx_sha or "",
                    context_size_bytes=ctx_size,
                    overall=wr.overall,
                    stale=bool(wr.stale),
                    result_json=result_json,
                    errors=wr.errors,
                )
                submission.verification_status = wr.overall
                submission.verification_detail = f"worker receipt {wr.request_id}"
                submission.save(update_fields=["verification_status", "verification_detail", "updated_at"])
            if created:
                previous = RouteSubmission.objects.select_for_update().filter(
                    journal_id=journal_id, surface=surface, host_object_id=host_object_id,
                    pk__lt=submission.pk,
                ).exclude(verification_status="invalidated")
                for prior in previous:
                    prior.mark_invalidated("superseded Janeway revision")
                    prior.save()
                    prior.verification_records.update(stale=True)
    finally:
        try:
            os.unlink(capture_path)
        except Exception:
            pass

    binding = {
        "article": article_id, "journal": journal_id, "host_object_id": host_object_id,
        "host_revision_id": host_revision_id, "revision_key": revision_key,
        "revision_key_source": "janeway" if revision_key != sha256 else "attachment-history+captured-digest",
        "captured_sha256": sha256, "captured_size": size, "attachment_reference": attachment.reference,
        "attachment_owner": owner, "verification_context": submission.verification_context,
        "original_untouched": True,
    }
    return submission, binding
