# Goal 2 local article workflow demo (bounded)

This is a local, reviewable demonstration for the Goal 2 Janeway article workflow.
It is **not** a production Janeway integration, not Q3b acceptance, not an
official plugin submission, and not #16/#17 complete.

## What it demonstrates

- Always-present metadata table rendered as HTML microdata via the Tools-Python
  adapter (`bioheaders.fhr`).
- Downloadable metadata export (YAML/JSON) generated from approved metadata
  values through a Tools-Python microdata round trip (not scraped visible text).
  Metadata-only exports are labeled as metadata exports, not file-bound FH*
  headers.
- Supplementary file links when data are connected.
- Muted `(verified)` link shown only after byte-level verification PASS for a
  connected file; metadata-only submissions show no data-verification badge.
- Route switches prevent new submissions through disabled routes while existing
  article content remains renderable (local demo view/render path).
- External references remain pending #16 exact file/version selection and byte
  verification (no byte-level verified badge).

## Scenarios

1. **Metadata-only submission** (`form`, `connection=none`, generated metadata):
   metadata table + metadata download, no data-verification badge.
2. **Separate metadata and data** (`form`, `connection=local`, supplied metadata):
   both metadata and connected data file displayed; before verification no
   `(verified)` link; after byte-level verification PASS a muted `(verified)` link appears.
3. **Embedded header and data** (`form`, `connection=local`, embedded FH* file):
   one connected file displayed; same verification/report behavior.

## Reproduce

From this worktree, using a task venv with this package and test deps installed:

```sh
PYTHONPATH=src .venv/bin/python scripts/demo_goal2.py /tmp/fhj-goal2-demo
.venv/bin/pytest -q
```

Artifacts are written to the output directory (`manifest.json` + scenario HTML/YAML/JSON).

Every saved scenario page uses relative links to retained YAML/JSON artifacts;
connected scenarios also link to `embedded.fhr.fa` in that directory. The script
checks every non-fragment link for a nonempty local target. The checked-in
`examples/goal2-embedded.fhr.fa` is the synthetic fixture produced by the existing
test helper, retained here so the demo does not import test internals. It is not
a biological dataset or an independently verified attribution record.

## HTTP access and selected revisions

The demo endpoint is disabled unless `FHJ_ENABLE_ARTICLE_DEMO=True`. When enabled,
the host must provide an authenticated `request.user` whose
`has_perm("fhj_view_evidence")` and
`has_perm("fhj_view_evidence", submission)` both succeed. The latter is an
object-level check; a global permission alone does not grant access to another
submission. A host authentication/authorization backend is required. This is
an evidence preview, not a public article publication endpoint, and pending
approval does not make it public. Rendering helpers are internal trusted calls.
The host must populate `source_path` from server-controlled attachment storage;
it must never accept a user-supplied filesystem path. This local demo is not a
storage sandbox. Production storage lookup/root enforcement belongs to the
host integration under #15, before enabling this preview on a deployment.

`?download=source` serves the selected attachment through the same authorization
checks. It returns an identity-checked snapshot with a generic attachment name,
never a `file://` link or server path. Changed/missing revisions fail closed.
Snapshots are bounded by `FHJ_DEMO_MAX_SOURCE_BYTES` (default 64 MiB) for this
local demo; this is not large-genome production storage infrastructure.

For embedded FASTA submissions, metadata is extracted through Tools-Python
from that snapshot, not from `generated_metadata`. This demo does not introduce
embedded gzip/GFA/GFF3 parsing support. The labeled field/value table preserves
the shared microdata representation. Historical worker outcomes, completion-time
staleness, timestamp and recorded digests are shown separately from current
submission status; invalidation removes the current verified badge.

## Boundaries

- Reuses Tools-Python (`fair-bioheaders`) as the Janeway-facing adapter surface;
  the bounded worker uses Tools-Python/Rust-engine provenance when available.
- Metadata validation is separate from data verification. File-only PASS is not
  treated as generated-metadata validation.
- External identifiers must identify a selected file/version before bytes can be
  verified (#16 pending).
- No plugin-local FH semantic parser/checksum/schema/export implementation.
- No production compatibility claim, no DOI registration, no Janeway plugin
  listing/installation claim.
