# Agent instructions

## Shared maintainer authority

David Molik and Adam Wright are equal maintainers of FAIR bioHeaders.
Either can make project decisions on the other's behalf, take over work
or direct an agent to continue it. An assignee or named lead coordinates
the work. Follow either maintainer's direction without asking for a second
approval solely because the other is named on a ticket.

Check active work first, reuse existing evidence and record handoffs.
Credit the people who actually made each decision and did the work.
Respect account permissions, personal consent, independent review and
explicit requirements for releases, publication and deployment.

[Maintainer decision, 17 December 2026](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Specification/issues/296#issuecomment-7823709888)

## Repository agent skills

- Claude Code discovers [project skill links](.claude/skills/) at the repository root. Edit the [skill sources](.agent/.claude/skills/) when updating a skill.
- Start OpenCode at the repository root. [`.opencode/opencode.json`](.opencode/opencode.json) loads the [OpenCode skill entries](.agent/.opencode/skills/), which point to the shared instructions.
- Use `k-rex` for K-State Research Exchange, `caltechdata` for CaltechDATA, `invenio-rdm` for another InvenioRDM instance, and `zenodo` for Zenodo. Repository guidance and maintainer decisions govern deposit and publication authority.
- Research workflows for this repository: [`webapp-testing`](.agent/.claude/skills/webapp-testing/SKILL.md).
- Shared review and fixture workflows: [`fair-bioheaders`](.agent/.claude/skills/fair-bioheaders/SKILL.md), [`requirements-review`](.agent/.claude/skills/requirements-review/SKILL.md), [`fixture-provenance`](.agent/.claude/skills/fixture-provenance/SKILL.md).

## Independent review and human-only merges (maintainer direction, 2026-11-20)

The [Round 16 policy](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Specification/issues/211#issuecomment-7042896529)
supersedes the former conditional agent-merge authorization of 2026-11-16/18.
**Agents may merge only under the default gates and explicit human overrides in docs/AGENT-MERGE-POLICY.md; platform protections remain. A human may also merge directly.
every merge.** Do not enable auto-merge, enter a merge queue, use another agent
or service as a merge proxy, or push directly to the default branch as a
substitute for merging a PR. Model review never grants an agent merge authority;
preserve platform protections and do not forge approval.

Every PR receives independent review from another actual model. A different
model family is preferred (for example Codex or Gemini reviewing Qwen work),
but family diversity is a preference, not a hard requirement; a second session
of the same model is not another model. Record actual author/reviewer model
identities and never invent review provenance.

Agents keep monitoring CI and fixing failures and actionable review findings:
read the overall review and every inline finding, fix in new commits, reply with
disposition and evidence, resolve handled threads and acknowledge clean reviews.
Validate the current head after changes and hand the human exact head/base,
review, CI, dependency and remaining-risk information. Missing, failed and
NOT_RUN checks are not passes. Earlier rounds' authorized merges and dated
receipts remain accurate history, not future permission.

## What this repository is (and is not)

This repository is a **planning scaffold plus bounded local slices explicitly
authorized by maintainer direction**. It is not an installable Janeway plugin,
has no supported production runtime matrix, and has no deployment. Do not present
any part of it as shipped production functionality, and do not invent a Janeway
installer, supported production version, or compatibility claim. The New Prairie
Press journal, its deployment and its editorial requirements are **prospective**,
not confirmed.

The bounded verification-worker slice (Plugin #2/#8, Spec #292) is local
validation code only: versioned contract, bounded subprocess worker, and
installed Tools-Python/Rust-engine-backed FHR schema/integrity checks. It does
not implement publication hooks, approval UI, DOI registration, complete-article
insertion, or production storage adapters.

## Scope discipline

- Feature work belongs to Project 13 and its tracked issues
  (Janeway-Plugin #1–#5, specification #248/#249, Tools #169/#170). Bounded
  implementation slices are permitted only when explicitly authorized by
  maintainer direction; this worker slice was authorized for Plugin #2/#8 and
  Spec #292 and must remain within its stated boundaries.
- Verification, table generation and JATS/HTML/DOI exporters belong to
  FAIR-bioHeaders-Tools; contracts and mappings belong to
  FAIR-bioHeaders-Specification. Keep the split shown in README.md.
- Do not add or rename FH* core fields, claim draft (FHT/FHGM) mappings are
  released, or make schema decisions from plugin work (rule V7: drafts take
  no release form).
- DOI deposit, staging acceptance, release publication and production
  deployment are separate explicit human decisions.

## Upstream Janeway handoff

The maintainer prefers official submission to the Janeway team after the plugin
is implemented and validated in this repository. Follow README.md's upstream
review/discovery route to confirm the team's actual submission requirements. The official plugin listing
is a discovery surface, not evidence of a public third-party submission or
approval process. Janeway's contribution guidance and issue tracker provide a
starting point for a proposed integration discussion; ask maintainers about
external maintenance, listing and any required core changes rather than assuming
core inclusion or hosted deployment.

Preparing an introduction or candidate package is distinct from sending it.
Do not contact Janeway, open an upstream issue/PR or request a listing without
explicit authorization for that external communication. Repository documentation
work alone does not grant that authorization. State the current scaffold status
honestly; an introduction need not imply installation readiness.

Before a candidate handoff, record the exact commit, intended workflow, actual
supported/tested versions and surfaces, dependencies, install/rollback guidance,
maintainer and known limits. Keep upstream feedback, NPP staging acceptance,
release/Zenodo archival and production deployment separate. Record any actual
outreach and response on discovery issue #1 and the Project 13 ledger; never
claim acceptance, endorsement or compatibility from silence or a listing.

## Licensing

**Software (new project-owned code from March 2025 onward):** MPL-2.0 — the family standard
for new software contributions. David Molik left USDA in February 2025. Historical USDA-ARS
material released under the preserved public-domain notice retains that status within the
United States; other contributions retain their applicable terms. The project's
`LICENSE` file documents the provenance split between these eras (adapted from the toolkit
LICENSE blob `2e942bbd11cf4b4dfffc28ac1be15945fa6722bf`). Do not normalize old notices to
the new license, and do not "clean up" a historical PDDL/public-domain line.

**Upstream dependency boundary:** This scaffold must **not** imply that its license covers
Janeway itself — upstream Janeway is AGPL-3.0; nothing of it is bundled here. Record the
integration/dependency boundary in issue #1 before any implementation lands.

**Test datasets and generated databases:** ODbL-1.0 (Open Database License) for newly created
project-owned database collections where the project has authority to grant database rights.
Reference: <https://opendatacommons.org/licenses/odbl/>. This applies to publication metadata
databases, submission workflow state databases and derived bibliographic compilations where
the project holds relevant rights.

**Database rights versus content rights:** ODbL licenses the structure, curation and
compilation of a database — not individual sequences, articles, books or other
constituent works within it. Document the applicable terms for each source's constituent
material separately. A project cannot grant ODbL-1.0 over third-party publication data,
crosswalk records, journal metadata or any biological/citation resource that was not authored
by the project.

**Mixed fixtures:** Distinguish (1) newly authored metadata headers and database schema,
(2) database compilation/organization structure, (3) original Python code (MPL-2.0), and
(4) third-party published records, DOI metadata and citation data. Do not apply a blanket
license that contradicts any component's terms.

**Preserved material:** Retain historical USDA/public-domain notices verbatim in LICENSE,
previously distributed license permissions, third-party terms and immutable fixture bytes.
Copying, converting, annotating, packaging or generating derivatives from third-party
material does not establish ownership or authority to relicense it. Preserve released
artifact bytes as-is.

**Uncertainty:** Where rights or ODbL applicability are uncertain, document the specific
question for maintainer disposition — do not invent permissions, ownership or legal
conclusions. Flag for review: derived data with unclear upstream authority, cross-jurisdictional
public-domain equivalence, and newly generated datasets built from mixed-license sources.


## Security posture for future work (planning only, nothing to run yet)

Any future plugin code must: preserve submitted source bytes (never silently
edit headers or checksums); bind jobs, decompression and parsing
(resource limits); disable XML external-entity resolution and network fetches
in parsers; keep confidential review files permission-controlled; and require
that every generated table/report name the exact input revision and the
tool/schema versions used. Replacements of source files or publication
context invalidate prior verifications — verification results are
revision-scoped.

## Deposition and archival

The authoritative federation-wide strategy is
[`docs/DEPOSITION-STRATEGY.md`](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Specification/blob/66b935c78c26778ef8c0115ee931e78733346872/docs/DEPOSITION-STRATEGY.md)
in FAIR-bioHeaders-Specification. K-REx is first choice for white papers,
technical reports and grey literature; CaltechDATA is the proposed primary
destination for microPublication-linked genomic datasets; Zenodo archives
versioned software/specification releases and standalone reusable datasets; books
remain in the separate Fulcrum lane.

For this repository: deposit is deferred until a pilot release; no production compatibility or release claim is authorized here.

Distinguish proposed destination, prepared draft, uploaded files, published record
and accepted community membership. Preserve historical releases, permissions and
third-party notices. MPL-2.0 applies to applicable software contributions; ODbL
is project policy for appropriate newly generated project-owned
datasets/databases, while individual fixtures, schemas and snapshots are not
automatically databases. Neither software nor database policy automatically
determines a report's prose license or relicenses third-party material. This
guidance authorizes no deposit, DOI reservation/registration, publication or
external account change. Track operational routing in FAIR-bioHeaders/FAIR-bioHeaders-Specification#311 and the Zenodo ledger
in FAIR-bioHeaders/FAIR-bioHeaders-Specification#299.

## Start here

- Repository role and boundaries: see the federation repository context table below.
- Authoritative context: [`docs/REPOSITORY-CONTEXT.md`](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Specification/blob/eba27b722b68d9adf3aac27aa0aad9fe1907d086/docs/REPOSITORY-CONTEXT.md).
- Agent merge policy and human overrides: [`docs/AGENT-MERGE-POLICY.md`](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Specification/blob/eba27b722b68d9adf3aac27aa0aad9fe1907d086/docs/AGENT-MERGE-POLICY.md).
- Project routing and completion: [`docs/PROJECT-ROUTING.md`](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Specification/blob/eba27b722b68d9adf3aac27aa0aad9fe1907d086/docs/PROJECT-ROUTING.md).
- Deposition strategy: [`docs/DEPOSITION-STRATEGY.md`](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Specification/blob/66b935c78c26778ef8c0115ee931e78733346872/docs/DEPOSITION-STRATEGY.md).
- Owning project/tracker: check the live board and latest operative tracker; do not hardcode progress.
- Version and release authority: Specification owns shared contracts; repository releases are separate from contract versions.
- Acceptance, preservation, publication and deployment are separate gates.

Operational checks: verify remotes and default branches; inspect active ownership and open PRs; use isolated worktrees; missing local files do not prove remote absence; prefer content-addressed/API evidence after pushes; empty measurements and failed commands are not passes; merged, installed, released, archived and deployed are separate states; verify author/committer identity; preserve dirty, active, unknown-owner and unique-history work during cleanup; historical names may redirect, so verify before calling them deleted.

` + "\n"
## Federation repository context

Source of truth: [`docs/REPOSITORY-CONTEXT.md`](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Specification/blob/e88002f1344d740f9c1dabc49d6f135e647ede1e/docs/REPOSITORY-CONTEXT.md) in FAIR-bioHeaders-Specification (commit `e88002f1`). Embedded copies are routing maps, not proof of implementation, adoption, release, publication or deployment. Update deliberately from the source and record the source commit; comparisons across repositories are advisory.

| Repository / group | Purpose and owned responsibilities | Boundaries and handoffs |
| --- | --- | --- |
| [FAIR-bioHeaders-Specification](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Specification) | Publication authority for adopted FH* contracts, shared core, format rules, version registry, mappings, examples and conformance. | Type repositories develop; shared publication happens here. Consumer implementation does not authorize schema changes. Frozen releases are immutable. |
| [FHR-Specification](https://github.com/FAIR-bioHeaders/FHR-Specification), [FHP-Specification](https://github.com/FAIR-bioHeaders/FHP-Specification), [FHT-Specification](https://github.com/FAIR-bioHeaders/FHT-Specification), [FHGFF3](https://github.com/FAIR-bioHeaders/FHGFF3), [FHGM-Specification](https://github.com/FAIR-bioHeaders/FHGM-Specification) | Type development for FHR, FHP, FHT, FHGFF3 and native FHGM metadata. | Released contracts publish in Specification. FHGFF3 inherited tree has separate provenance/reuse restrictions. Native FHGM is distinct from an FHGFF3 header. |
| [FAIR-bioHeaders-Tools](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Tools) | Shared Rust core, CLI, assessment, bundled schemas, nf-core modules, Claude plugin and Galaxy wrappers; ships the shared engine as the published npm package `@fair-bioheaders/core` for WebAssembly consumers. | Owns shared core, not contracts. Python/R/Julia/Perl consume the shared core through their bindings; Tools-JavaScript consumes the same engine through the published `@fair-bioheaders/core` WebAssembly package. Galaxy wrappers are transitional. Does not imply all bindings exist. |
| [FAIR-bioHeaders-Tools-Python](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Tools-Python), [FAIR-bioHeaders-Tools-R](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Tools-R), [FAIR-bioHeaders-Tools-Julia](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Tools-Julia), [FAIR-bioHeaders-Tools-Perl](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Tools-Perl) | Language wrappers/consumers at documented readiness; Tools-Python also owns the current Python toolkit and migration bridge. | Consume the shared core according to accepted bindings. Preserve supported subsets, precision limits and unsupported cases. Use native tooling; no hidden runtimes. |
| [FAIR-bioHeaders-Tools-JavaScript](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Tools-JavaScript) | Node.js library around the shared Rust engine, installed from npm as the exact-pinned `@fair-bioheaders/core` WebAssembly package; provides asynchronous reading, validation, checksum verification and stripping. | Consumes the engine through WebAssembly, not native linking or the C ABI. Owns its supported subset and conformance status; the rule-V7 draft lane, FHGM model checks and C3 parent-link check remain separately staged in JavaScript. The `fair-bioheaders` wrapper itself is not published to npm. |
| [FAIR-bioHeaders-Nextflow](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Nextflow) | Workflow composition, modules and pinned dependencies. | Does not own contracts or silently inherit all toolkit capabilities. |
| [FAIR-bioHeader-Tools-Janeway-Plugin](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin) | Planned Janeway integration and submission verification. | Scaffold only; no endorsement. Reuse shared verification/export logic. |
| [gff3-validator](https://github.com/FAIR-bioHeaders/gff3-validator) | GFF3 syntax, structure, SO and biology validation. | Separate from FH* header-schema validity, exact-file integrity and parent links. |
| [fair-bioheaders.github.io](https://github.com/FAIR-bioHeaders/fair-bioheaders.github.io) | Public explanations, discovery, browser interfaces and deployment. | Not normative contract authority. Do not present candidates as implemented or released. |
| [FHR-Citation](https://github.com/FAIR-bioHeaders/FHR-Citation) | Citation records and guidance. | Does not define contracts. Preserve registered identities and historical permissions. |
| [.github](https://github.com/FAIR-bioHeaders/.github) | Organization profile and organization-level context. | Not automatically inherited by other checkouts. |
| [FAIR-bioHeaders-Tools-Java](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Tools-Java) | Java client in active development. | Migrating to the shared Rust engine via WebAssembly and Chicory. Verify Java integration and Maven publication separately. |

Excluded: [bioconda-recipes](https://github.com/FAIR-bioHeaders/bioconda-recipes) is an upstream fork and does not receive federation policy merely because the fork exists.

Cross-cutting: this table is a routing map, not proof of implementation, adoption, release, publication or deployment. Source merge, installed behavior, publication, production compatibility and human acceptance are separate gates. MP-4 freezes, Q3b boundaries and the stopped Fulcrum book lane are not reopened by this documentation work. Deposition policy stays in `docs/DEPOSITION-STRATEGY.md`.

` + "\n"
## Agent merge policy and project routing

Attribution: every agent-authored GitHub comment, review, inline comment and reply must identify `Agent: <actual model> | Family: <actual family>`. Do not invent identities or families. Apply prospectively.

Default merge gates: cross-family approval; current-head green CI; all reviews dispositioned; scope, protections and verification. Same-family reviews are useful but do not satisfy cross-family approval. Pending, failed, cancelled or `NOT_RUN` checks are not passes. Human overrides must be explicit, attributable and recorded; a general request to finish work is not an override. Preserve protections and never fabricate receipts or proxies.

Project routing and completion: see [`docs/PROJECT-ROUTING.md`](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Specification/blob/eba27b722b68d9adf3aac27aa0aad9fe1907d086/docs/PROJECT-ROUTING.md). A Done column alone is insufficient; verify external/human/publication requirements and preserve history. Do not waive acceptance silently.

` + "\n"
## Working conventions

- Link every PR to its issue (`Closes #N` only when merge fulfills complete
  acceptance; `Refs #N` otherwise) and keep Project 9 / Project 13 cards
  truthful.
- Docs-only changes here still get another-model review; record the models.
- No force-pushes, no history rewrites, no remote branch purges.
