# Bounded route integration slice (#15)

This document describes a bounded local integration slice for
[Plugin #15](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/15),
coordinated with [#2](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/2),
[#8](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/8),
and the bounded worker slice from PR #14 (snapshot `3fb3570948bbc46e30d5fa40b18e1d6ff244837f`).

Status: **bounded local integration slice**. It does **not** claim all of #15 complete.
#16 exact external file selection/verification and #17 table/microdata/table-derived
download acceptance remain separate dependencies with honest pending/unsupported states.

## Accepted decisions reflected

- Accepted November 30 product decisions (Spec #248 comment 7290896431 / Issue #15 body).
- December 1 Python-foundation clarification: Janeway plugin is Python/Django integration;
  it may consume FAIR-bioHeaders-Tools-Python as supported foundation/dependency through
  `Janeway Python plugin → supported Tools-Python API / bounded worker → shared Rust capabilities`.
  Shared FH semantics remain in Rust/Tools-Python APIs; plugin owns forms/settings/permissions/orchestration.

## Implemented in this slice

- Independently enabled route settings (`FHJ_ENABLE_FORM_ROUTE`, `FHJ_ENABLE_REFERENCE_ROUTE`,
  `FHJ_ENABLE_HYBRID_ROUTE`) with server-side enforcement (not UI hiding alone).
- Server-side permission checks for route submission and verification management.
- One revision-bound worker path for local connected-file verification via existing
  `build_request`/`run_worker_subprocess`/`evaluate_run` and installed Tools-Python worker.
- Submission provenance normalization: route, metadata source (supplied/embedded/form-generated),
  connection mode (none/local/external), host/source/context identities.
- Form-generated metadata has no optional verified badge, including hybrid external route.
  Required checks still gate publication/approval state.
- Intentionally metadata-only submissions are distinct from attached-file verification failures.
- Source/header/context/metadata changes invalidate affected jobs/approvals/table/download evidence.
- Disabling a route or disconnecting a file preserves existing submissions and does not bypass
  required failing checks (fail-closed).
- Honest pending/unsupported states for #16 external selection and #17 table/download.
- A host-owned attachment boundary: connected files, detached metadata documents and context
  files are addressed by a storage reference that the host store resolves server-side; a
  submission value can no longer name a filesystem path. See
  [attachment-boundary.md](attachment-boundary.md).

## Not claimed / remaining dependencies

- **#16** exact external DOI/INSDC file/version/archive-member selection and external-byte
  verification. External routes are recorded as `pending_dependency:#16`.
- **#17** HTML microdata table and table-derived metadata/header download. Table/download
  fields are explicit `pending_dependency:#17` / invalidated; no download acceptance claimed.
- **#3** publication hook/approval UI/end-to-end Janeway integration.
- The production storage adapter: the local slice ships a local attachment adapter and a
  documented store contract; a Janeway deployment supplies its own store.
- Q3b production compatibility, complete article insertion, DOI registration, or deployment.

## Installed dependency identity (local test run)

- Python package under test: `fair-bioheaders-janeway==0.0.1.dev0` (editable from this worktree).
- Installed Tools-Python dependency: `fair-bioheaders==0.14.0` (PyPI) as resolved by
  `pyproject.toml`; dependency pin in `pyproject.toml` points to Tools-Python commit
  `4b877f29222881862e7c653d8c80cb24c430cf3a` for the bounded worker slice.
- Django: `5.2.20` (test environment). pytest: `9.2.0`.
- Rust engine/binding package `fair_bioheaders_tools` was **not** installed in this venv;
  worker provenance reports engine/backend as observed at runtime. Integration test
  validates through installed `bioheaders.npp_report` worker path.

## Native test evidence

Command (worktree, venv `/Users/molik/Code/FHR/.venvs/janeway-15`):

```sh
python -m pytest tests/routes -q
python -m pytest tests/test_contract.py tests/test_adapter.py tests/test_security_regressions.py -q
```

Observed: `15 passed` (routes), `25 passed` (existing contract/adapter/security regressions).

## Boundaries

- No plugin-local FH semantic parser/checksum/schema/export implementation.
- No fabricated metadata, identifiers, consent, or DOIs.
- No Q3b compatibility claim; no repetition of completed local PostgreSQL/fragment-XSD experiments.
- Missing/failed/NOT_RUN/pending dependency checks are not passes.
