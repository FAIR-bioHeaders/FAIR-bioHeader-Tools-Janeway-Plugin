# Article experience guide (authors, editors, prospective installers)

This is the single user-facing guide to the **intended article experience** of
the FAIR-bioHeaders Janeway plugin: what authors and editors will see, what
installers can rely on, and what is still being built. Implementation details
stay in the slice documents ([worker slice](worker-slice.md),
[route integration slice](route-integration-slice.md)); this guide does not
duplicate them.

**Status labels used below:**

- **Exists today (local slice)** — merged, tested code in this repository. It
  runs locally; it is *not* an installable Janeway plugin, a supported
  production runtime, or a deployment.
- **Intended (accepted direction)** — maintainer-accepted product direction
  (2026-11-30 decisions, [Specification #248 comment 7290896431](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Specification/issues/248#issuecomment-7290896431);
  Python-foundation clarification 2026-12-01 on [Specification #292](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Specification/issues/292)).
  Not shipped behavior.
- **Requires qualification** — still needs implementation, installed-artifact
  acceptance, or production evidence before anyone may rely on it.

This repository is a planning scaffold plus bounded local slices. There is no
supported Janeway plugin installation command, no production compatibility
(Q3b) claim, and no deployment. Do not treat any description below as a working
UI control, screenshot, or supported command beyond what the slice documents
actually show.

## 1. The metadata table is always present

**Intended:** every accepted plugin-managed article presentation includes an
FH* HTML microdata table generated from the approved metadata values — for all
submission routes, including metadata-only submissions.

**Requires qualification:** the rendered article table is not implemented yet.
The merged route slice records honest `pending_dependency:#17` table state
([Plugin #17](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/17));
article presentation integration is
[Plugin #3](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/3).

## 2. The table offers a header/metadata download

**Intended:** the table carries an accessible **Download metadata/header**
control. The downloadable document is generated from the table's approved
machine-readable microdata values — not scraped visible cell text, and not a
silently returned unrelated stored original header. Metadata-only submissions
get a usable metadata download; a file-bound FH* header is offered only when a
verified connected file exists, and formats are labeled accurately (YAML/JSON
metadata vs file-bound header).

**Requires qualification:** no download control exists today. The route slice
records `pending_dependency:#17` download state. A shared Rust microdata
export API source slice is merged in Tools, but
[Tools #244](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Tools/issues/244)
remains open and installed-binding acceptance for the plugin download chain is
still pending (see the latest wheel/binding notes on
[Plugin #17](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/17)).
Downloads must be invalidated/regenerated when the table, source or context
changes.

## 3. Metadata-only submissions never imply data verification

**Intended:** a deliberately metadata-only submission shows the table and a
metadata download, with **no data link and no verification badge**. It is a
distinct, intentional mode — not a failed attached-file verification.

**Exists today (local slice):** the route slice distinguishes
`intentionally_metadata_only` submissions from attached-file verification
failures, and form-generated metadata never receives the optional verified
badge (including the hybrid route with external data). Required validation
still applies; the absent badge is a display limitation, never a waiver.

## 4. One file or two, depending on the submission

**Intended:** when metadata and data are submitted separately (detached
YAML/JSON metadata + raw data file, or form metadata + connected file), the
article displays **both files**. When the FH* header is embedded in the data
file, the article displays **one file**. External-data submissions link the
selected external file/version and distinguish external hosting from
Janeway-local attachments.

**Exists today (local slice):** submission provenance is normalized (route;
metadata source supplied/embedded/form-generated; connection mode
none/local/external; host/source/context identities) into one shared worker
path. **Requires qualification:** the article-level file display itself is
part of the unimplemented presentation integration (#3), and external
selection depends on #16.

## 5. The “(verified)” link

**Intended:** a muted, readable **“(verified)”** link appears **only after
successful byte-level verification** of the selected file, and opens the
relevant verification report. It is never shown for form-generated metadata —
an intentional display policy, not a claim that no report exists: a connected
file (including the hybrid route's external data) can have its own
verification report while the form-generated metadata still gets no badge.
The badge's absence never softens a required check. Failed required checks
block publication.

**Exists today (local slice):** the bounded worker produces revision-bound
verification results/reports locally (schema validity and exact-file checksum
layers; parent/biology/projection layers honestly `not-run`/`unsupported` —
see [worker-slice.md](worker-slice.md)). **Requires qualification:** there is
no article UI, badge rendering, or report link yet (#3); external-file
verification depends on #16. Verification is revision-scoped: replacing a
source file or changing publication context invalidates earlier
verification/approval; corrections create new revisions; submitted headers and
checksums are never silently edited.

## 6. DOI/INSDC resolution alone is not verification

**Intended:** a DOI may identify a multi-file record; an INSDC accession has
versions and representations. The author must select the **exact intended
file/version (and archive member where applicable)**, and verification applies
to the bytes of that selected object — identifier resolution alone is never
schema or integrity verification. Ambiguous/unresolved selections are rejected,
not silently defaulted. The selected identifier/version/file, digest and
report provenance are recorded. No recurring remote monitoring, mandatory
expiry, or automatic badge expiration is required; re-evaluation happens when
the submitted selected identity/header/context changes.

**Requires qualification:** external selection and bounded retrieval are not
implemented; the route slice records external routes as
`pending_dependency:#16`
([Plugin #16](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/16)).

## 7. Submission routes are independently enabled

**Intended:** three journal capabilities — Janeway **form**, existing
**reference** (DOI/INSDC), and **hybrid** (external data + form metadata) —
are enabled independently. They feed one shared verification/publication
machinery, not three copies of semantic code.

**Exists today (local slice):** independent settings
(`FHJ_ENABLE_FORM_ROUTE`, `FHJ_ENABLE_REFERENCE_ROUTE`, `FHJ_ENABLE_HYBRID_ROUTE`;
conservative defaults: disabled), server-side enforcement and permission
checks (not UI hiding alone). **Disabling a route preserves existing
submissions and attachments and never waives required validation** —
disconnecting/hiding/turning off a route must not silently bypass a required
failing check (fail-closed). Source/header/context/form-metadata changes
invalidate affected jobs, approvals, and table/download evidence.

**Attachments:** a connected file, a detached metadata document and a context
file are addressed by a host attachment reference; the host-owned store
resolves it server-side and the submission stays bound to the bytes it
captured. A submission value cannot name a filesystem path
(see [attachment-boundary.md](attachment-boundary.md)).

**Requires qualification:** this is local-slice behavior with native tests
(see [route-integration-slice.md](route-integration-slice.md)); behavior in an
actual Janeway deployment, with real editorial workflows and storage, still
requires the production integration (#3), staging pilot (#4) and Q3b evidence.

## 8. Integration chain and distribution path

**Accepted direction:** `Janeway Python plugin → supported Tools-Python API /
bounded worker → shared Rust capabilities`. The plugin owns forms, settings,
permissions, jobs and editorial workflow; FH* semantics (parsing, checksums,
schema validation, export) stay in the shared Rust core consumed through
Tools-Python. No plugin-local FH parser/exporter.

**Preferred distribution path:** implement and qualify the plugin in this
repository first, then submit a pinned candidate through the Janeway team's
confirmed official plugin submission/review route (see README,
“Upstream Janeway review and plugin discovery”). **No submission, listing,
endorsement or acceptance has happened**, and no documented public third-party
upload/approval process has been established for this project. Upstream
contact requires explicit authorization.

## Forward-only scope

The plugin is for **subsequent submissions/publications after activation**.
Articles published before plugin implementation/activation are outside the
initial scope: no legacy-table reconstruction, backfill, or old-table parsing
compatibility is required or claimed. Historical published content and
accepted profile artifacts are preserved unchanged.

## What exists today, in one place

| Capability | State | Evidence |
| --- | --- | --- |
| Versioned verification worker contract, bounded subprocess, installed Tools-Python/Rust-backed FHR schema/integrity checks, stale/revision binding | Exists today (local slice) | [worker-slice.md](worker-slice.md), PR #14 |
| Independent route settings + server-side enforcement/permissions, provenance normalization, metadata-only distinction, form-generated no-badge rule, invalidation, fail-closed route disable | Exists today (local slice) | [route-integration-slice.md](route-integration-slice.md), PR #18 |
| Article microdata table + table-derived download | Intended; `pending_dependency:#17` | [#17](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/17), [Tools #244](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Tools/issues/244) |
| Exact external DOI/INSDC file/version selection + byte verification | Intended; `pending_dependency:#16` | [#16](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/16) |
| Publication hooks, approval UI, badge/report links, complete-article insertion | Intended; requires qualification | [#2](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/2), [#3](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/3) |
| Host-owned attachment boundary (storage references resolved server-side, namespace/revision/actor bound) | Exists today (local slice, local adapter + documented store contract) | [attachment-boundary.md](attachment-boundary.md) |
| Production storage (Janeway file storage adapter, retention, backup, deployment) | Intended; requires qualification | [#3](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/3) |
| Janeway installation, supported runtime matrix, Q3b production compatibility, staging pilot, release | Not available; separate gates | [#1](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/1), [#4](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/4), [#5](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/5) |

Local install/test commands for the slices are in the [README](../README.md)
and the slice documents; they install the bounded local packages only, not a
Janeway plugin.

## Coordination

Parent trackers: [Specification #292](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Specification/issues/292),
[Specification #248](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Specification/issues/248),
[Project 13](https://github.com/orgs/FAIR-bioHeaders/projects/13).
Public readiness page: [family website Janeway page](https://github.com/FAIR-bioHeaders/fair-bioheaders.github.io/blob/main/_pages/janeway-plugin.md).
Missing, failed, NOT_RUN or pending-dependency checks are never passes.
