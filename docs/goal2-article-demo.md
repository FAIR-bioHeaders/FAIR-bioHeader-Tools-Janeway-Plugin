# Goal 2 local article workflow demo (bounded)

This is a local, reviewable demonstration for the Goal 2 Janeway article workflow.
It is **not** a production Janeway integration, not Q3b acceptance, not an
official plugin submission, and not #16/#17 complete.

## What it demonstrates

- Always-present metadata table rendered as HTML microdata via the Tools-Python
  adapter (`bioheaders.fhr`), with labelled field/value rows, a caption and
  accessible headers. The shared microdata stays inside the table cells, so
  the table itself is the machine-readable representation and the shared parser
  reads the rendered table back to the same approved values.
- The approved values are read from the revision they were approved in: an
  embedded header is read from an identity-checked snapshot of the connected
  carrier, a detached document from an identity-checked snapshot of that
  document. A stored payload never replaces an embedded header, and a supplied
  payload that contradicts the connected carrier is disclosed, not displayed.
- Downloadable metadata export (YAML/JSON) generated from the rendered table's
  machine-readable microdata (a shared round trip), not scraped visible text.
  A file-bound FH* header download is offered when a file is connected; a
  metadata-only submission has no file-bound header and says so.
- Supplementary file links when data are connected. The connected file is
  served through the plugin's permission-checked HTTP endpoint; no local
  filesystem path and no `file://` URL appears in the page.
- Muted `(verified)` link shown only after byte-level verification PASS for a
  connected file; metadata-only submissions show no data-verification badge.
- The verification report shows the **current** submission status and the
  **recorded** outcome separately, labelled as a historical snapshot, with the
  recorded request identity, time and tool provenance.
- The article preview is disabled unless the host enables it
  (`FHJ_ENABLE_ARTICLE_DEMO`), and every request needs an authenticated account
  with the evidence-viewing permission, globally and for the object.
- Route switches prevent new submissions through disabled routes while existing
  article content remains renderable (local demo view/render path).
- External references remain pending #16 exact file/version selection and byte
  verification (no byte-level verified badge).

## Scenarios

1. **Metadata-only submission** (`form`, `connection=none`, generated metadata):
   metadata table + metadata download, no data-verification badge, no
   file-bound header.
2. **Separate metadata and data** (`form`, `connection=local`, supplied
   metadata): the detached FH* metadata document and the connected data file
   are displayed as separate artifacts. Before verification there is no
   `(verified)` link; the muted `(verified)` link appears only after the
   detached check passes. That check establishes the correspondence between the
   supplied document and the connected bytes: the document must be schema valid
   and the file-bound checksum it declares must equal the checksum the shared
   toolkit recomputes over the canonical combination of the approved values and
   the connected data bytes.
3. **Embedded header and data** (`form`, `connection=local`, embedded FH* file):
   one connected file displayed; the metadata table shows that file's own
   header values, and the bounded worker verifies the carrier's schema and
   byte integrity.

## Reproduce

From this worktree, using a task venv with this package and test deps installed:

```sh
PYTHONPATH=src .venv/bin/python scripts/demo_goal2.py /tmp/fhj-goal2-demo
.venv/bin/pytest -q
```

Artifacts are written to the output directory (`manifest.json` + scenario
HTML/YAML/JSON + the retained assembly artifacts). Every link in a saved page
points at a file in that directory, so the pages work offline; the script
fails if a saved page points at a missing or non-relative artifact.

## Boundaries

- Reuses Tools-Python (`fair-bioheaders`) as the Janeway-facing adapter surface;
  the bounded worker uses Tools-Python/Rust-engine provenance when available.
  The plugin implements no FH* rule of its own: no checksum algorithm, no
  schema validator, no header parser, no exporter.
- Metadata validation is separate from data verification. File-only PASS is not
  treated as generated-metadata validation.
- External identifiers must identify a selected file/version before bytes can be
  verified (#16 pending).
- The article page and every download require an authenticated account with the
  evidence-viewing permission. Sequential submission ids are not access
  control, and connected files are served only for the captured revision.
- Connected files, detached metadata documents and context files are addressed
  by a **host attachment reference**, not by a path. The host-owned store
  resolves the reference server-side, and the submission stays bound to the
  bytes it captured. See [attachment-boundary.md](attachment-boundary.md).
- The attachment boundary is a local adapter with a documented contract. A
  Janeway deployment supplies its own store; the plugin's adapter is not
  production storage.
- The detached metadata check (`fair-bioheaders-janeway-detached-check/1`) runs
  the shared toolkit in the plugin process, because the connected data file of a
  detached submission carries no FH* header for the worker subprocess to check.
  It is a plugin-local contract, separate from the bounded worker contract
  (`fair-bioheaders-janeway-worker/1`).
- No production compatibility claim, no DOI registration, no Janeway plugin
  listing/installation claim. The #17 production integration (Janeway rendering,
  JATS handling, release) is still open.
