# Bounded verification worker slice

This document describes the bounded local verification-worker slice added for
[Plugin #2](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/2)
and [Plugin #8](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/8),
coordinated under
[Specification #292](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Specification/issues/292).

Status: **bounded local slice**. This is not a production Janeway integration,
not a publication hook, not an approval UI, not a DOI registration path, and not
a complete-article insertion/storage adapter. It does not claim Q3b production
compatibility.

## Scope

The slice implements:

`Janeway-side request adapter → bounded isolated Python worker → installed Tools-Python API → supported Rust-engine capabilities`

Janeway workflow/permissions/publication code stays outside this slice. The worker
reuses installed `fair-bioheaders` / `fair-bioheaders-tools` behavior; it does not
implement a header parser, checksum algorithm, schema validator, or exporter.

## Versioned contract

Contract version: `fair-bioheaders-janeway-worker/1`.

### Request

| Field | Type | Meaning |
| --- | --- | --- |
| `contract_version` | string | Must be `fair-bioheaders-janeway-worker/1`. |
| `request_id` | string | Caller-supplied request id. |
| `surface` | `"journal" \| "preprint"` | Janeway surface. |
| `source` | object identity | Captured source object/revision/bytes. |
| `context` | object identity or omitted | Optional captured context bytes. |
| `require_rust_engine` | bool | If true, worker errors when Rust engine is unavailable/inactive. |

Object identity fields: `object_id`, `revision_id`, `sha256`, `size_bytes`,
`path`, optional `media_type`. `sha256`/`size_bytes` bind observed bytes; they do
not by themselves prove revision history or immutable storage.

### Result

The result includes: `contract_version`, `request_id`, `surface`, `source`,
`source_observed`, `context`, `context_observed`, `provenance`, `layers`,
`overall`, `stale`, `errors`.

Layer statuses: `pass`, `fail`, `error`, `unsupported`, `not-run`.
Overall is conservative over active verification layers.

This slice reports active FHR schema/integrity behavior. `parent_links` is
`not-run` unless explicitly requested by a future slice; `projection` is
`unsupported` in this slice; `biology` is `not-run`.

## Bounded subprocess execution

The adapter executes:

```text
<python> -m fair_bioheaders_janeway.worker --request <request.json> --output <result.json>
```

with explicit arguments (no shell interpolation), timeout, child kill/wait on
timeout, bounded stdout/stderr capture, bounded request/result file sizes, and
temp-file isolation. Nonzero exit, malformed result, and unavailable runtime are
reported as `WorkerExecutionError` kinds.

## Stale/revision binding

The worker checks observed source/context bytes before and after verification.
The adapter rejects stale completion when request identity, observed identity, or
current source/context bytes disagree. A digest match is observed byte identity,
not proof of immutable storage.

Process-group cleanup is POSIX-scoped (`start_new_session` + `killpg`); on
Windows the adapter uses process kill/wait only and descendant cleanup is
best-effort.

## Fail-closed publication posture (preserved for later integration)

This slice does not implement publication gating. Later integration must preserve
accepted Project 13 rules: structural N/A only; error/unavailable/not-run/stale/
unknown blocks publication; review/proofing remains available; maintainer merge
overrides do not bypass publication gate; revision binding must be rechecked.

## Install / test

```console
python3 -m venv .venv
.venv/bin/pip install -e '.[test]'
# Runtime prerequisite: PyPI fair-bioheaders==0.14.0 lacks bioheaders.npp_report/_engine.
# The package metadata pins the compatible Tools-Python commit directly:
# fair-bioheaders @ git+https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Tools-Python.git@4b877f29222881862e7c653d8c80cb24c430cf3a
# Optional Rust engine wheel (pinned immutable release):
# .venv/bin/pip install fair-bioheaders-tools==0.1.0
BIOHEADERS_ENGINE=rust FHR_REQUIRE_ENGINE=1 .venv/bin/pytest -q
```

For installed-package evidence, run tests outside the source checkout with
`PYTHONPATH` unset and record package versions, wheel/artifact identities, and
`provenance.engine`.

## Dependency / licensing notes

- This repository: MPL-2.0 for applicable new contributions (see `LICENSE`).
- Runtime dependency: `fair-bioheaders` (Tools-Python). Optional engine:
  `fair-bioheaders-tools` (Rust engine wheel) when Rust-backed execution is
  selected/required.
- No Janeway source is bundled. Janeway upstream is AGPL-3.0; integration
  boundary remains separate and must be recorded before production integration.
