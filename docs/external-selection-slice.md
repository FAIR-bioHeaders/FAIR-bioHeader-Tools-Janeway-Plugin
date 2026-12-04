# Bounded external-file selection slice (#16)

This document describes the bounded local implementation slice for
[Plugin #16](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/16),
coordinated with [Specification #292](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Specification/issues/292)
and Project 13. It builds on the merged #15 route slice and the Goal 2 article
demo; it does not duplicate their selection/verification logic and does not
modify host-controlled local attachment storage (`routes/source.py`).

Status: **bounded local slice with deterministic fixtures**. It is not live
DOI/INSDC provider integration, not a production retrieval service, and not a
Q3b compatibility claim.

## Implemented boundary

- **Identifier preservation.** The submitted DOI (bare or resolver URL) or
  INSDC accession (with or without `.version`) is preserved verbatim in
  `external_reference`. Parsing normalizes only for fixture lookup; resolution
  is never treated as verification.
- **Deterministic local repository responses.** `FixtureRepository` reads a
  local `records.json` (identifier → record response) plus local fixture byte
  files under `files/<record_id>/<version>/<name>`. **No network access, no
  URL downloader, no live-provider compatibility.** Only the `local-fixture`
  provider is supported; any other provider value is an accurate
  `unsupported_provider` result.
- **Exact selection.** `select_file` records repository record id, version and
  concrete file identity (name, recorded SHA-256, size, media type, archive
  flag). Multiple eligible files require an explicit selection
  (`ambiguous_selection` otherwise); multiple versions require an explicit
  version or an accession version (`version_ambiguous` otherwise); a selected
  file/version that is not present is rejected (`missing_file` /
  `version_not_found`). Nothing silently defaults to the first attachment or
  the latest version.
- **Archive members.** Member selection is rejected with an accurate
  `unsupported_archive_member` result. Whole-archive files can be selected as
  concrete file identities; member extraction is outside this slice.
- **Three distinct states.** `selected` (identity recorded) →
  `external_download_status="downloaded"` (fixture bytes captured into a
  plugin-owned capture directory with a size bound and path confinement) →
  `external_byte_verification_status` (observed digest/size compared with the
  repository-recorded identity). Byte-verified is **not** FH-verified.
  Each capture allocates an **exclusive private file** (`mkstemp`, original
  extension preserved for shared format classification): distinct selections
  never share or overwrite a capture path, failure cleanup removes only the
  newly allocated file, and destination-setup failures are recorded as
  `capture_unavailable` fail-closed.
- **Shared FH semantics.** `dispatch_verification` for a selected,
  byte-verified external capture falls through to the **existing**
  revision-bound worker path (installed Tools-Python / optional Rust engine)
  using the captured identity in `source_*`; no plugin-local FH parser,
  checksum or schema logic is added. Before dispatch, the capture identity
  (object/revision/digest/size) must still match the recorded external
  selection exactly; any desynchronization is rejected fail-closed (`stale`).
  `apply_source_change` is rejected for external submissions (capture identity
  is managed by `select_external_file`). The pre-dispatch stale guard re-reads
  the captured bytes; changed bytes yield `stale`, fail-closed.
- **Revision behavior.** `apply_host_revision_change` preserves the selection
  identity across a submission revision while invalidating prior
  approval/verification/badge/table/download evidence (verification is
  revision-scoped). A changed selection invalidates prior evidence before the
  new identity is recorded.
- **Route gating.** `select_external_file` enforces the route capability
  server-side: disabling the reference/hybrid route prevents new selection
  (`RouteDisabled`) without hiding or deleting existing records;
  `apply_route_disabled` keeps required blocking checks blocking.
- **Fail-closed publication.** `publication_blockers` adds
  `external_byte_verification_not_pass:#16` when a selection exists but byte
  identity does not pass, and a state-specific
  `external_selection_{pending|error|unsupported}:#16` blocker otherwise.
  Selection errors/unsupported states keep the submission blocked. A failed
  re-selection/capture clears the prior selection/capture identity so audit
  state never presents a stale successful selection as current.

## Explicitly unsupported / not implemented

- Live DOI/INSDC resolution, remote retrieval, redirects, credential handling
  and provider-specific behavior (no live provider is contacted or implied).
- Archive-member extraction/verification.
- Detached-metadata correspondence for **external** captures: the existing
  detached path snapshots the local attached file through host-controlled
  storage; generalizing it to external captures is a separate work package.
  Dispatch records an honest `unsupported` state for that combination.
- Recurring remote monitoring / badge expiry (not required by the accepted
  direction; re-evaluation happens on identity/context/revision change).
- Production storage adapters, publication hooks, Janeway UI, Q3b compatibility.

## Tests (native, deterministic)

`tests/routes/test_external_selection.py` covers: single-file auto-selection
with exact identity; multiple-file ambiguity and explicit resolution; missing
selected file; version ambiguity, accession-version pinning and explicit
version selection; version-change invalidation; archive-member unsupported
result; byte-identity mismatch (downloaded but not byte-verified, fail-closed);
unsupported provider/identifier; capture limit, fixture path confinement
(escaping relative and absolute names) and absent fixture bytes; exclusive
capture paths (sanitization-colliding names) with prior-capture preservation;
unusable capture directory recorded fail-closed; capture
failure after a successful selection clearing stale identity; non-external
connection rejection; `apply_source_change` rejection for external captures;
dispatch rejection of desynchronized capture identity; host-revision
preservation with invalidation;
route-disable gating with record preservation; external detached-metadata
honest unsupported dispatch; dispatch gating on selection/byte-verification;
installed-worker verification of captured FH-bearing bytes plus the stale
guard; hybrid form-generated no-badge policy.

Local run identity (supplementary; CI is authoritative): Python 3.15.2,
Django 5.2.20, pytest 9.2.0, `fair-bioheaders` installed from Tools-Python
commit `4b877f29222881862e7c653d8c80cb24c430cf3a` (pinned); Rust engine wheel
not installed in the local venv (worker provenance reports the observed
backend). Full suite: **94 passed** (including 21 selection tests).

## Remaining #16 work packages

1. Live-provider bounded retrieval (allowlisted schemes/sources, redirect and
   resolved-address checks, credential isolation, timeouts/size/decompression
   limits) under its own security review — deliberately not implemented here.
2. Archive-member selection/extraction with safe member handling.
3. Detached-metadata correspondence for external captures.
4. Article-level badge/report link wiring (#3) and production acceptance.
