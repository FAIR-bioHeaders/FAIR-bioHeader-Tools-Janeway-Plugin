# MPL-2.0
from __future__ import annotations

import pytest

pytestmark = pytest.mark.contract

import pytest

from fair_bioheaders_janeway.contract import (
    CONTRACT_VERSION,
    ContractError,
    ObjectIdentity,
    VerificationRequest,
    VerificationResult,
    LayerResult,
    ObservedIdentity,
)


def _source(tmp_path):
    p = tmp_path / "src.fhr.fasta"
    p.write_text("x", encoding="utf-8")
    return ObjectIdentity(
        object_id="obj-1",
        revision_id="rev-1",
        sha256="a" * 64,
        size_bytes=1,
        path=str(p),
    )


def test_request_round_trip(tmp_path):
    req = VerificationRequest(
        contract_version=CONTRACT_VERSION,
        request_id="r1",
        surface="journal",
        source=_source(tmp_path),
    )
    again = VerificationRequest.from_dict(req.to_dict())
    assert again == req


def test_request_rejects_unknown_surface(tmp_path):
    data = VerificationRequest(CONTRACT_VERSION, "r1", "journal", _source(tmp_path)).to_dict()
    data["surface"] = "blog"
    with pytest.raises(ContractError):
        VerificationRequest.from_dict(data)


def test_request_rejects_unknown_fields(tmp_path):
    data = VerificationRequest(CONTRACT_VERSION, "r1", "journal", _source(tmp_path)).to_dict()
    data["unexpected"] = True
    with pytest.raises(ContractError):
        VerificationRequest.from_dict(data)


def test_result_round_trip(tmp_path):
    req = VerificationRequest(CONTRACT_VERSION, "r1", "journal", _source(tmp_path))
    result = VerificationResult(
        contract_version=CONTRACT_VERSION,
        request_id="r1",
        surface="journal",
        source=req.source.to_dict(),
        source_observed=ObservedIdentity("a" * 64, 1, req.source.path),
        context=None,
        context_observed=None,
        provenance={"worker_contract_version": CONTRACT_VERSION},
        layers=[LayerResult(name="schema", status="pass", detail="valid")],
        overall="pass",
        stale=False,
        errors=[],
    )
    again = VerificationResult.from_dict(result.to_dict())
    assert again.to_dict() == result.to_dict()


def test_result_rejects_bad_layer_status(tmp_path):
    req = VerificationRequest(CONTRACT_VERSION, "r1", "journal", _source(tmp_path))
    result = VerificationResult(
        contract_version=CONTRACT_VERSION,
        request_id="r1",
        surface="journal",
        source=req.source.to_dict(),
        source_observed=None,
        context=None,
        context_observed=None,
        provenance={},
        layers=[LayerResult(name="schema", status="pass")],
        overall="pass",
        stale=False,
    ).to_dict()
    result["layers"][0]["status"] = "maybe"
    with pytest.raises(ContractError):
        VerificationResult.from_dict(result)
