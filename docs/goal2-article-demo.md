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
