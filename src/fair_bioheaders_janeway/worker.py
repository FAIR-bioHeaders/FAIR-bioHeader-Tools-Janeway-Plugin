# MPL-2.0
"""Bounded verification worker.

Runs as an isolated subprocess. Reads a versioned JSON request, verifies the
captured source bytes against the request identity, executes supported FHR
schema/integrity checks through the installed Tools-Python API, and writes a
versioned JSON result. It does not implement header parsing, checksum
algorithms, schema validation, or exporters.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any

from .contract import (
    CONTRACT_VERSION,
    ContractError,
    LayerResult,
    ObservedIdentity,
    VerificationRequest,
    VerificationResult,
)

MAX_REQUEST_BYTES = 1024 * 1024
MAX_RESULT_BYTES = 2 * 1024 * 1024


def _sha256_file(path: Path) -> tuple[str, int]:
    h = hashlib.sha256()
    size = 0
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
            size += len(chunk)
    return h.hexdigest(), size


def _observe(path: str) -> ObservedIdentity:
    p = Path(path)
    digest, size = _sha256_file(p)
    return ObservedIdentity(sha256=digest, size_bytes=size, path=str(p))


def _provenance() -> dict[str, Any]:
    prov: dict[str, Any] = {
        "worker_contract_version": CONTRACT_VERSION,
        "python": sys.version.split()[0],
        "platform": sys.platform,
    }
    try:
        import importlib.metadata as md

        prov["fair_bioheaders_version"] = md.version("fair-bioheaders")
    except Exception as exc:  # pragma: no cover - exercised by unavailable-runtime tests
        prov["fair_bioheaders_version"] = None
        prov["fair_bioheaders_version_error"] = f"{type(exc).__name__}: {exc}"
    try:
        import importlib.metadata as md

        prov["fair_bioheaders_tools_version"] = md.version("fair-bioheaders-tools")
    except Exception:
        prov["fair_bioheaders_tools_version"] = None

    engine: dict[str, Any] = {"requested": None, "active": None, "backend": None}
    try:
        from bioheaders import _engine

        engine["backend"] = _engine.engine()
        engine["active"] = bool(_engine.active())
    except Exception as exc:
        engine["error"] = f"{type(exc).__name__}: {exc}"
    try:
        import fair_bioheaders_tools as tools

        engine["tools_version"] = getattr(tools, "__version__", None)
        engine["abi"] = getattr(tools, "ABI_VERSION", None)
    except Exception as exc:
        engine["tools_import_error"] = f"{type(exc).__name__}: {exc}"
    prov["engine"] = engine
    try:
        from bioheaders.npp_report import PROFILE_COMMIT, PROFILE_NAME, PROFILE_VERSION

        prov["npp_profile"] = {
            "name": PROFILE_NAME,
            "version": PROFILE_VERSION,
            "commit": PROFILE_COMMIT,
            "adoption_status": "pending",
        }
    except Exception as exc:
        prov["npp_profile_error"] = f"{type(exc).__name__}: {exc}"
    return prov


def _set_engine(require_rust: bool, prov: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    prov["engine"]["requested"] = "rust" if require_rust else "default"
    try:
        from bioheaders import _engine

        if require_rust:
            _engine.set_engine("rust")
        prov["engine"]["backend"] = _engine.engine()
        prov["engine"]["active"] = bool(_engine.active())
    except Exception as exc:
        msg = f"{type(exc).__name__}: {exc}"
        prov["engine"]["selection_error"] = msg
        if require_rust:
            errors.append(f"rust engine required but unavailable: {msg}")
    if require_rust and not prov.get("engine", {}).get("active"):
        if not errors:
            errors.append("rust engine required but not active")
    return errors


REQUIRED_LAYER_NAMES = (
    "source_identity",
    "schema",
    "integrity",
    "parent_links",
    "projection",
    "biology",
)


def _layer(name: str, status: str, detail: str | None = None, **diagnostics: Any) -> LayerResult:
    return LayerResult(name=name, status=status, detail=detail, diagnostics=diagnostics)  # type: ignore[arg-type]


def _ensure_required_layers(layers: list[LayerResult]) -> list[LayerResult]:
    present = {l.name for l in layers}
    out = list(layers)
    for name in REQUIRED_LAYER_NAMES:
        if name not in present:
            out.append(_layer(name, "not-run", "not evaluated in this execution path"))
    return out


def _run_verification(request: VerificationRequest) -> VerificationResult:
    prov = _provenance()
    errors = _set_engine(request.require_rust_engine, prov)

    source_observed = None
    context_observed = None
    stale = False
    layers: list[LayerResult] = []

    # Observe and bind source bytes before verification.
    try:
        source_observed = _observe(request.source.path)
    except Exception as exc:
        errors.append(f"source read failed: {type(exc).__name__}: {exc}")
        layers.append(_layer("source_identity", "error", str(exc)))
        return VerificationResult(
            contract_version=CONTRACT_VERSION,
            request_id=request.request_id,
            surface=request.surface,
            source=request.source.to_dict(),
            source_observed=None,
            context=request.context.to_dict() if request.context else None,
            context_observed=None,
            provenance=prov,
            layers=_ensure_required_layers(layers),
            overall="error",
            stale=False,
            errors=errors,
        )

    if (
        source_observed.sha256 != request.source.sha256
        or source_observed.size_bytes != request.source.size_bytes
    ):
        stale = True
        errors.append(
            "source identity mismatch: captured bytes do not match request source identity"
        )
        layers.append(
            _layer(
                "source_identity",
                "fail",
                "observed source bytes differ from request identity",
                expected_sha256=request.source.sha256,
                observed_sha256=source_observed.sha256,
                expected_size_bytes=request.source.size_bytes,
                observed_size_bytes=source_observed.size_bytes,
            )
        )
        return VerificationResult(
            contract_version=CONTRACT_VERSION,
            request_id=request.request_id,
            surface=request.surface,
            source=request.source.to_dict(),
            source_observed=source_observed,
            context=request.context.to_dict() if request.context else None,
            context_observed=None,
            provenance=prov,
            layers=_ensure_required_layers(layers),
            overall="fail",
            stale=True,
            errors=errors,
        )

    layers.append(
        _layer(
            "source_identity",
            "pass",
            "observed source bytes match request identity",
            sha256=source_observed.sha256,
            size_bytes=source_observed.size_bytes,
        )
    )

    if request.context is not None:
        try:
            context_observed = _observe(request.context.path)
            if (
                context_observed.sha256 != request.context.sha256
                or context_observed.size_bytes != request.context.size_bytes
            ):
                stale = True
                errors.append("context identity mismatch: captured bytes do not match request context identity")
                layers.append(
                    _layer(
                        "context_identity",
                        "fail",
                        "observed context bytes differ from request identity",
                        expected_sha256=request.context.sha256,
                        observed_sha256=context_observed.sha256,
                    )
                )
                return VerificationResult(
                    contract_version=CONTRACT_VERSION,
                    request_id=request.request_id,
                    surface=request.surface,
                    source=request.source.to_dict(),
                    source_observed=source_observed,
                    context=request.context.to_dict(),
                    context_observed=context_observed,
                    provenance=prov,
                    layers=_ensure_required_layers(layers),
                    overall="fail",
                    stale=True,
                    errors=errors,
                )
            layers.append(
                _layer(
                    "context_identity",
                    "pass",
                    "observed context bytes match request identity",
                    sha256=context_observed.sha256,
                    size_bytes=context_observed.size_bytes,
                )
            )
        except Exception as exc:
            errors.append(f"context read failed: {type(exc).__name__}: {exc}")
            layers.append(_layer("context_identity", "error", str(exc)))
            return VerificationResult(
                contract_version=CONTRACT_VERSION,
                request_id=request.request_id,
                surface=request.surface,
                source=request.source.to_dict(),
                source_observed=source_observed,
                context=request.context.to_dict(),
                context_observed=None,
                provenance=prov,
                layers=_ensure_required_layers(layers),
                overall="error",
                stale=False,
                errors=errors,
            )

    if errors:
        # e.g. rust required but unavailable
        layers.append(_layer("runtime", "error", "; ".join(errors)))
        return VerificationResult(
            contract_version=CONTRACT_VERSION,
            request_id=request.request_id,
            surface=request.surface,
            source=request.source.to_dict(),
            source_observed=source_observed,
            context=request.context.to_dict() if request.context else None,
            context_observed=context_observed,
            provenance=prov,
            layers=_ensure_required_layers(layers),
            overall="error",
            stale=False,
            errors=errors,
        )

    # Execute supported FHR schema/integrity checks via installed API.
    try:
        from bioheaders.npp_report import build_report
    except Exception as exc:
        errors.append(f"installed Tools-Python API unavailable: {type(exc).__name__}: {exc}")
        layers.append(_layer("runtime", "error", errors[-1]))
        return VerificationResult(
            contract_version=CONTRACT_VERSION,
            request_id=request.request_id,
            surface=request.surface,
            source=request.source.to_dict(),
            source_observed=source_observed,
            context=request.context.to_dict() if request.context else None,
            context_observed=context_observed,
            provenance=prov,
            layers=_ensure_required_layers(layers),
            overall="error",
            stale=False,
            errors=errors,
        )

    try:
        report = build_report(request.source.path)
    except Exception as exc:
        errors.append(f"verification execution failed: {type(exc).__name__}: {exc}")
        layers.append(_layer("verification", "error", errors[-1]))
        return VerificationResult(
            contract_version=CONTRACT_VERSION,
            request_id=request.request_id,
            surface=request.surface,
            source=request.source.to_dict(),
            source_observed=source_observed,
            context=request.context.to_dict() if request.context else None,
            context_observed=context_observed,
            provenance=prov,
            layers=_ensure_required_layers(layers),
            overall="error",
            stale=False,
            errors=errors,
        )

    # Bind the toolkit report to the captured request bytes. A fresh path read
    # alone is insufficient: endpoint hashes can be restored after a swapped read.
    report_input = report.get("input") if isinstance(report, dict) else None
    if not isinstance(report_input, dict):
        errors.append("verification report missing input identity")
        layers.append(_layer("verification", "error", errors[-1]))
        return VerificationResult(
            contract_version=CONTRACT_VERSION,
            request_id=request.request_id,
            surface=request.surface,
            source=request.source.to_dict(),
            source_observed=source_observed,
            context=request.context.to_dict() if request.context else None,
            context_observed=context_observed,
            provenance=prov,
            layers=_ensure_required_layers(layers),
            overall="error",
            stale=False,
            errors=errors,
        )
    reported_sha = str(report_input.get("sha256_physical", ""))
    reported_size = report_input.get("bytes_physical")
    if reported_size is None:
        reported_size = report_input.get("bytes")
    if reported_size is None:
        reported_size = report_input.get("size_bytes")
    reported_stable = report_input.get("stable_during_report")
    prov["report_input_sha256_physical"] = reported_sha
    prov["report_input_bytes_physical"] = reported_size
    prov["report_input_stable_during_report"] = reported_stable
    if reported_sha != request.source.sha256 or reported_size != request.source.size_bytes:
        stale = True
        errors.append(
            "verification report identity does not match request: "
            f"expected sha256={request.source.sha256} size={request.source.size_bytes}, "
            f"got sha256={reported_sha} size={reported_size}"
        )
        layers.append(
            _layer(
                "report_input_identity",
                "fail",
                "toolkit report captured bytes differ from requested identity",
                expected_sha256=request.source.sha256,
                observed_sha256=reported_sha,
                expected_size=request.source.size_bytes,
                observed_size=reported_size,
            )
        )
        return VerificationResult(
            contract_version=CONTRACT_VERSION,
            request_id=request.request_id,
            surface=request.surface,
            source=request.source.to_dict(),
            source_observed=source_observed,
            context=request.context.to_dict() if request.context else None,
            context_observed=context_observed,
            provenance=prov,
            layers=_ensure_required_layers(layers),
            overall="fail",
            stale=True,
            errors=errors,
        )
    if reported_stable is not True:
        stale = True
        errors.append("verification report was not stable during capture")
        layers.append(_layer("report_input_identity", "fail", "toolkit report indicates unstable capture"))
        return VerificationResult(
            contract_version=CONTRACT_VERSION,
            request_id=request.request_id,
            surface=request.surface,
            source=request.source.to_dict(),
            source_observed=source_observed,
            context=request.context.to_dict() if request.context else None,
            context_observed=context_observed,
            provenance=prov,
            layers=_ensure_required_layers(layers),
            overall="fail",
            stale=True,
            errors=errors,
        )

    prov["npp_report_outcome"] = report.get("outcome")
    prov["schema_provenance"] = report.get("schema_provenance")
    prov["tool"] = report.get("tool")
    prov["profile"] = report.get("profile")
    prov["certification"] = report.get("certification")
    prov["execution_note"] = (
        "schema/integrity executed through installed Tools-Python bioheaders.npp_report.build_report; "
        "Rust engine usage is reported in provenance.engine.active/backend. "
        "Python orchestration may still supply part of the execution path."
    )

    report_layers = report.get("layers", {})
    # Schema
    schema = report_layers.get("schema", {})
    schema_outcome = str(schema.get("outcome", "not-run"))
    schema_status = "pass" if schema_outcome == "valid" else "fail" if schema_outcome in {"invalid", "refused-unsupported-schema"} else "error" if schema_outcome == "error" else "not-run"
    layers.append(_layer("schema", schema_status, schema_outcome, npp=schema))
    # Integrity
    integrity = report_layers.get("integrity", {})
    integrity_outcome = str(integrity.get("outcome", "not-run"))
    integrity_status = "pass" if integrity_outcome == "pass" else "fail" if integrity_outcome in {"fail", "mismatch"} else "error" if integrity_outcome == "error" else "not-run"
    layers.append(_layer("integrity", integrity_status, integrity_outcome, npp=integrity))
    # Parent links - not requested in this bounded slice
    parent = report_layers.get("parent_links", {})
    layers.append(_layer("parent_links", "not-run", "not requested by this bounded worker slice", npp=parent))
    # Projection/publication - explicitly not in scope
    layers.append(_layer("projection", "unsupported", "projection/publication integration is outside this bounded worker slice"))
    layers.append(_layer("biology", "not-run", "biological checks are outside this bounded worker slice"))

    # Recheck source identity after verification to detect replacement during processing.
    try:
        post = _observe(request.source.path)
        if post.sha256 != request.source.sha256 or post.size_bytes != request.source.size_bytes:
            stale = True
            errors.append("source changed during verification: post-verification identity mismatch")
            layers.append(_layer("post_verification_source_identity", "fail", "source bytes changed during verification"))
    except Exception as exc:
        stale = True
        errors.append(f"post-verification source read failed: {type(exc).__name__}: {exc}")
        layers.append(_layer("post_verification_source_identity", "error", str(exc)))

    if request.context is not None:
        try:
            post_ctx = _observe(request.context.path)
            if post_ctx.sha256 != request.context.sha256 or post_ctx.size_bytes != request.context.size_bytes:
                stale = True
                errors.append("context changed during verification: post-verification identity mismatch")
                layers.append(_layer("post_verification_context_identity", "fail", "context bytes changed during verification"))
        except Exception as exc:
            stale = True
            errors.append(f"post-verification context read failed: {type(exc).__name__}: {exc}")
            layers.append(_layer("post_verification_context_identity", "error", str(exc)))

    # Overall: conservative. Any error/stale/fail dominates.
    statuses = [l.status for l in layers if l.name not in {"parent_links", "projection", "biology"}]
    if stale or any(s == "fail" for s in statuses):
        overall = "fail"
    elif any(s == "error" for s in statuses):
        overall = "error"
    elif any(s == "unsupported" for s in statuses):
        overall = "unsupported"
    elif statuses and all(s == "pass" for s in statuses):
        overall = "pass"
    else:
        overall = "not-run"

    return VerificationResult(
        contract_version=CONTRACT_VERSION,
        request_id=request.request_id,
        surface=request.surface,
        source=request.source.to_dict(),
        source_observed=source_observed,
        context=request.context.to_dict() if request.context else None,
        context_observed=context_observed,
        provenance=prov,
        layers=_ensure_required_layers(layers),
        overall=overall,  # type: ignore[arg-type]
        stale=stale,
        errors=errors,
    )


def _load_request(path: Path) -> VerificationRequest:
    data = path.read_bytes()
    if len(data) > MAX_REQUEST_BYTES:
        raise ContractError(f"request exceeds MAX_REQUEST_BYTES ({MAX_REQUEST_BYTES})")
    try:
        obj = json.loads(data.decode("utf-8"))
    except Exception as exc:
        raise ContractError(f"request is not valid UTF-8 JSON: {exc}") from exc
    return VerificationRequest.from_dict(obj)


def _write_result(path: Path, result: VerificationResult) -> None:
    data = json.dumps(result.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(data) > MAX_RESULT_BYTES:
        # Keep a small diagnostic result rather than writing an oversized payload.
        small = VerificationResult(
            contract_version=result.contract_version,
            request_id=result.request_id,
            surface=result.surface,
            source=result.source,
            source_observed=result.source_observed,
            context=result.context,
            context_observed=result.context_observed,
            provenance={"worker_contract_version": CONTRACT_VERSION, "result_truncated": True},
            layers=_ensure_required_layers([_layer("worker", "error", "result exceeded MAX_RESULT_BYTES")]),
            overall="error",
            stale=result.stale,
            errors=list(result.errors) + ["result exceeded MAX_RESULT_BYTES"],
        )
        data = json.dumps(small.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    path.write_bytes(data)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Bounded FAIR-bioHeaders Janeway verification worker")
    parser.add_argument("--request", required=True, help="Path to JSON request file")
    parser.add_argument("--output", required=True, help="Path to write JSON result file")
    args = parser.parse_args(argv)

    request_path = Path(args.request)
    output_path = Path(args.output)
    try:
        request = _load_request(request_path)
    except Exception as exc:
        # We cannot produce a fully bound result without a valid request; emit minimal error.
        err = {
            "contract_version": CONTRACT_VERSION,
            "request_id": None,
            "error": f"{type(exc).__name__}: {exc}",
            "ok": False,
        }
        output_path.write_text(json.dumps(err, sort_keys=True), encoding="utf-8")
        return 2

    result = _run_verification(request)
    _write_result(output_path, result)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
