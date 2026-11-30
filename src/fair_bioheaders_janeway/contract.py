# MPL-2.0
"""Versioned request/result contract for the bounded Janeway verification worker.

The contract is transport JSON. It captures source/context identity so results
can be rejected when they are stale relative to the captured revision. A digest
match is evidence of observed byte identity for the captured object; it does not
by itself prove revision history or immutable storage.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

CONTRACT_VERSION = "fair-bioheaders-janeway-worker/1"
SUPPORTED_CONTRACT_VERSIONS = {CONTRACT_VERSION}
SURFACES = ("journal", "preprint")
LAYER_STATUSES = ("pass", "fail", "error", "unsupported", "not-run")
OVERALL_OUTCOMES = ("pass", "fail", "error", "unsupported", "not-run")
# Versioned active-layer contract for worker/1. Every successful result must
# contain exactly these layer names once.
REQUIRED_LAYER_NAMES = (
    "source_identity",
    "schema",
    "integrity",
    "parent_links",
    "projection",
    "biology",
)

Surface = Literal["journal", "preprint"]
LayerStatus = Literal["pass", "fail", "error", "unsupported", "not-run"]


class ContractError(ValueError):
    """Request or result failed contract validation."""


@dataclass(frozen=True)
class ObjectIdentity:
    """Identity of a source or context object/revision.

    ``sha256`` and ``size_bytes`` bind the captured bytes. ``revision_id`` and
    ``object_id`` are caller-supplied identifiers from the host system; this
    worker does not verify revision history.
    """

    object_id: str
    revision_id: str
    sha256: str
    size_bytes: int
    path: str
    media_type: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        if data["media_type"] is None:
            data.pop("media_type")
        return data

    @staticmethod
    def from_dict(data: Any, *, field_name: str) -> "ObjectIdentity":
        if not isinstance(data, dict):
            raise ContractError(f"{field_name} must be an object")
        required = ["object_id", "revision_id", "sha256", "size_bytes", "path"]
        missing = [k for k in required if k not in data]
        if missing:
            raise ContractError(f"{field_name} missing required fields: {', '.join(missing)}")
        object_id = _str(data["object_id"], f"{field_name}.object_id")
        revision_id = _str(data["revision_id"], f"{field_name}.revision_id")
        sha256 = _sha256(data["sha256"], f"{field_name}.sha256")
        size_bytes = _non_negative_int(data["size_bytes"], f"{field_name}.size_bytes")
        path = _str(data["path"], f"{field_name}.path")
        media_type = data.get("media_type")
        if media_type is not None:
            media_type = _str(media_type, f"{field_name}.media_type")
        extra = set(data) - {"object_id", "revision_id", "sha256", "size_bytes", "path", "media_type"}
        if extra:
            raise ContractError(f"{field_name} has unknown fields: {', '.join(sorted(extra))}")
        return ObjectIdentity(
            object_id=object_id,
            revision_id=revision_id,
            sha256=sha256,
            size_bytes=size_bytes,
            path=path,
            media_type=media_type,
        )


@dataclass(frozen=True)
class VerificationRequest:
    contract_version: str
    request_id: str
    surface: Surface
    source: ObjectIdentity
    context: ObjectIdentity | None = None
    require_rust_engine: bool = False

    def to_dict(self) -> dict[str, Any]:
        data = {
            "contract_version": self.contract_version,
            "request_id": self.request_id,
            "surface": self.surface,
            "source": self.source.to_dict(),
            "require_rust_engine": self.require_rust_engine,
        }
        if self.context is not None:
            data["context"] = self.context.to_dict()
        return data

    @staticmethod
    def from_dict(data: Any) -> "VerificationRequest":
        if not isinstance(data, dict):
            raise ContractError("request must be an object")
        allowed = {
            "contract_version",
            "request_id",
            "surface",
            "source",
            "context",
            "require_rust_engine",
        }
        extra = set(data) - allowed
        if extra:
            raise ContractError(f"request has unknown fields: {', '.join(sorted(extra))}")
        version = _str(data.get("contract_version"), "contract_version")
        if version not in SUPPORTED_CONTRACT_VERSIONS:
            raise ContractError(
                f"unsupported contract_version {version!r}; supported: {sorted(SUPPORTED_CONTRACT_VERSIONS)}"
            )
        request_id = _str(data.get("request_id"), "request_id")
        surface = _str(data.get("surface"), "surface")
        if surface not in SURFACES:
            raise ContractError(f"surface must be one of {SURFACES}")
        source = ObjectIdentity.from_dict(data.get("source"), field_name="source")
        context = None
        if "context" in data and data["context"] is not None:
            context = ObjectIdentity.from_dict(data["context"], field_name="context")
        require_rust = data.get("require_rust_engine", False)
        if not isinstance(require_rust, bool):
            raise ContractError("require_rust_engine must be a boolean")
        return VerificationRequest(
            contract_version=version,
            request_id=request_id,
            surface=surface,  # type: ignore[arg-type]
            source=source,
            context=context,
            require_rust_engine=require_rust,
        )


@dataclass(frozen=True)
class LayerResult:
    name: str
    status: LayerStatus
    detail: str | None = None
    diagnostics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"name": self.name, "status": self.status}
        if self.detail is not None:
            data["detail"] = self.detail
        if self.diagnostics:
            data["diagnostics"] = self.diagnostics
        return data


def _str(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value:
        raise ContractError(f"{field_name} must be a non-empty string")
    return value


def _sha256(value: Any, field_name: str) -> str:
    v = _str(value, field_name)
    if len(v) != 64 or any(c not in "0123456789abcdef" for c in v.lower()):
        raise ContractError(f"{field_name} must be a lowercase/hex SHA-256 digest")
    return v.lower()


def _non_negative_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ContractError(f"{field_name} must be a non-negative integer")
    return value


@dataclass(frozen=True)
class ObservedIdentity:
    """Observed identity of bytes read by the worker."""

    sha256: str
    size_bytes: int
    path: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(data: Any, *, field_name: str) -> "ObservedIdentity":
        if not isinstance(data, dict):
            raise ContractError(f"{field_name} must be an object")
        allowed = {"sha256", "size_bytes", "path"}
        extra = set(data) - allowed
        if extra:
            raise ContractError(f"{field_name} has unknown fields: {', '.join(sorted(extra))}")
        return ObservedIdentity(
            sha256=_sha256(data.get("sha256"), f"{field_name}.sha256"),
            size_bytes=_non_negative_int(data.get("size_bytes"), f"{field_name}.size_bytes"),
            path=_str(data.get("path"), f"{field_name}.path"),
        )


@dataclass(frozen=True)
class VerificationResult:
    contract_version: str
    request_id: str
    surface: Surface
    source: dict[str, Any]
    source_observed: ObservedIdentity | None
    context: dict[str, Any] | None
    context_observed: ObservedIdentity | None
    provenance: dict[str, Any]
    layers: list[LayerResult]
    overall: LayerStatus
    stale: bool
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "contract_version": self.contract_version,
            "request_id": self.request_id,
            "surface": self.surface,
            "source": self.source,
            "source_observed": self.source_observed.to_dict() if self.source_observed else None,
            "context": self.context,
            "context_observed": self.context_observed.to_dict() if self.context_observed else None,
            "provenance": self.provenance,
            "layers": [l.to_dict() for l in self.layers],
            "overall": self.overall,
            "stale": self.stale,
            "errors": list(self.errors),
        }
        return data

    @staticmethod
    def from_dict(data: Any) -> "VerificationResult":
        if not isinstance(data, dict):
            raise ContractError("result must be an object")
        allowed = {
            "contract_version",
            "request_id",
            "surface",
            "source",
            "source_observed",
            "context",
            "context_observed",
            "provenance",
            "layers",
            "overall",
            "stale",
            "errors",
        }
        extra = set(data) - allowed
        if extra:
            raise ContractError(f"result has unknown fields: {', '.join(sorted(extra))}")
        version = _str(data.get("contract_version"), "contract_version")
        if version not in SUPPORTED_CONTRACT_VERSIONS:
            raise ContractError(f"unsupported contract_version {version!r}")
        request_id = _str(data.get("request_id"), "request_id")
        surface = _str(data.get("surface"), "surface")
        if surface not in SURFACES:
            raise ContractError(f"surface must be one of {SURFACES}")
        source = data.get("source")
        if not isinstance(source, dict):
            raise ContractError("source must be an object")
        source_observed = None
        if data.get("source_observed") is not None:
            source_observed = ObservedIdentity.from_dict(data["source_observed"], field_name="source_observed")
        context = data.get("context")
        if context is not None and not isinstance(context, dict):
            raise ContractError("context must be an object or null")
        context_observed = None
        if data.get("context_observed") is not None:
            context_observed = ObservedIdentity.from_dict(data["context_observed"], field_name="context_observed")
        provenance = data.get("provenance")
        if not isinstance(provenance, dict):
            raise ContractError("provenance must be an object")
        raw_layers = data.get("layers")
        if not isinstance(raw_layers, list):
            raise ContractError("layers must be an array")
        layers = []
        for i, raw in enumerate(raw_layers):
            if not isinstance(raw, dict):
                raise ContractError(f"layers[{i}] must be an object")
            name = _str(raw.get("name"), f"layers[{i}].name")
            status = _str(raw.get("status"), f"layers[{i}].status")
            if status not in LAYER_STATUSES:
                raise ContractError(f"layers[{i}].status must be one of {LAYER_STATUSES}")
            detail = raw.get("detail")
            if detail is not None:
                detail = _str(detail, f"layers[{i}].detail")
            diagnostics = raw.get("diagnostics", {})
            if not isinstance(diagnostics, dict):
                raise ContractError(f"layers[{i}].diagnostics must be an object")
            allowed_l = {"name", "status", "detail", "diagnostics"}
            extra_l = set(raw) - allowed_l
            if extra_l:
                raise ContractError(f"layers[{i}] has unknown fields: {', '.join(sorted(extra_l))}")
            layers.append(LayerResult(name=name, status=status, detail=detail, diagnostics=diagnostics))  # type: ignore[arg-type]
        overall = _str(data.get("overall"), "overall")
        if overall not in OVERALL_OUTCOMES:
            raise ContractError(f"overall must be one of {OVERALL_OUTCOMES}")
        stale = data.get("stale")
        if not isinstance(stale, bool):
            raise ContractError("stale must be a boolean")
        errors = data.get("errors")
        if not isinstance(errors, list) or not all(isinstance(e, str) for e in errors):
            raise ContractError("errors must be an array of strings")
        return VerificationResult(
            contract_version=version,
            request_id=request_id,
            surface=surface,  # type: ignore[arg-type]
            source=source,
            source_observed=source_observed,
            context=context,
            context_observed=context_observed,
            provenance=provenance,
            layers=layers,
            overall=overall,  # type: ignore[arg-type]
            stale=stale,
            errors=list(errors),
        )
