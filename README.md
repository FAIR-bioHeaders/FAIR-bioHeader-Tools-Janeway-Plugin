# FAIR-bioHeader-Tools-Janeway-Plugin

Janeway integration for verified FAIR-bioHeaders (FH*) metadata tables in genomic data-note papers.

**Status: planning scaffold plus bounded local verification-worker and route-integration slices.** This repository is not an installable Janeway plugin, has no supported production runtime matrix, and has no deployment. The New Prairie Press journal and deployment are prospective; publisher requirements and agreement remain to be confirmed.

**User-facing guide:** [docs/ARTICLE-EXPERIENCE.md](docs/ARTICLE-EXPERIENCE.md) describes the intended article experience for authors, editors and prospective installers — the always-present metadata table and its download, metadata-only submissions, file display, the “(verified)” link, exact external-file verification, independently enabled routes, and the integration/distribution path — with explicit labels for what exists today, what is intended, and what still requires qualification.

The bounded worker slice (Refs [#2](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/2), [#8](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/8)) provides a versioned request/result contract, bounded subprocess adapter, and installed Tools-Python/Rust-engine-backed FHR schema/integrity checks for local validation. It does **not** implement publication hooks, approval UI, DOI registration, complete-article insertion, or production storage adapters. See [docs/worker-slice.md](docs/worker-slice.md).

The bounded route-integration slice (Refs [#15](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/15)) adds independently enabled form/reference/hybrid route settings with server-side enforcement and permissions, provenance normalization, the form-generated no-verified-badge rule, metadata-only distinction, invalidation and fail-closed route-disable behavior for local validation. External file selection (#16) and table/download (#17) remain honest pending dependencies. See [docs/route-integration-slice.md](docs/route-integration-slice.md).

The host-owned attachment boundary (Refs [#15](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/15)) replaces the earlier assumption that a connected file's path was server-controlled: a submission value now carries only a storage reference, which the host-owned store resolves server-side inside a controlled root, bound to the submission's namespace, the captured revision and the acting account. The local slice ships a local adapter and a documented store contract for a deployment to implement; it is not production storage. See [docs/attachment-boundary.md](docs/attachment-boundary.md).

## Intended workflow

An author submits a manuscript with an FH* data file. The plugin preserves the original revision, calls the family toolkit to validate metadata and verify file integrity, and presents a generated table and report for author/editor review. Approved outputs feed JATS XML tables, the tested HTML/microdata rendering and compatible DOI registration metadata. The user-facing description of this experience, with current-state labels, is in [docs/ARTICLE-EXPERIENCE.md](docs/ARTICLE-EXPERIENCE.md).

Replacing a source file or editing publication context invalidates its earlier verification/table approval. Corrections create new revisions; the plugin must not silently edit submitted headers or checksums.

“Verified” reports individual checks actually run: schema validity, exact-file checksum, available parent-file checks and separately executed biological checks. JATS validity and DOI deposit readiness are separate results. A checksum match is not scientific certification. Remote references or header-only records cannot establish file integrity without the identified bytes.

## Architecture

- **This repository:** Janeway registration/settings, upload/revision handling, jobs, permissions, editorial approval, production integration and operations guidance.
- [FAIR-bioHeaders-Tools](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Tools): reusable parsing, schema selection, checksum verification and deterministic JATS/DOI exporters.
- [FAIR-bioHeaders-Specification](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Specification): published contracts, reviewed mapping semantics and normative fixtures.
- [Family website](https://github.com/FAIR-bioHeaders/fair-bioheaders.github.io): public documentation and worked examples.

Use [mapping issue #56](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Specification/issues/56) as the semantic foundation. JATS, HTML and DOI outputs should reuse reviewed source/context values while reporting target-specific omissions and conflicts. Keep the paper, dataset and metadata record distinct, including their creators, identifiers, dates and versions. DOI registration metadata is agency-specific; preparing an export does not register a DOI or authorize publication.

Begin with FHR. Other types require demonstrated contract, toolkit and binding support. FHT and native FHGM contracts are separately published, but this scaffold has
no implemented integration for them. Contract publication alone does not deliver
a Janeway binding or plugin.

## Work plan

Coordination: [Project 13](https://github.com/orgs/FAIR-bioHeaders/projects/13). Parent tracker: [specification #248](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Specification/issues/248).

| Step | Deliverable | Issue |
| --- | --- | --- |
| 1 | Confirm NPP editorial workflow, Janeway extension points and deployment targets | [FAIR-bioHeader-Tools-Janeway-Plugin#1](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/1) |
| 2 | Define the NPP/Janeway JATS, HTML and DOI metadata mapping slice | [FAIR-bioHeaders-Specification#249](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Specification/issues/249) |
| 3 | Build a standalone FHR verification and JATS table export prototype for Janeway | [FAIR-bioHeaders-Tools#169](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Tools/issues/169) |
| 4 | Prepare DOI metadata from the reviewed genomic data-note source and context | [FAIR-bioHeaders-Tools#170](https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Tools/issues/170) |
| 5 | Implement revision-aware FH* submission verification and editorial approval | [FAIR-bioHeader-Tools-Janeway-Plugin#2](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/2) |
| 6 | Integrate approved JATS tables, HTML microdata and DOI metadata in production | [FAIR-bioHeader-Tools-Janeway-Plugin#3](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/3) |
| 7 | Run an agreed NPP staging genomic data-note pilot | [FAIR-bioHeader-Tools-Janeway-Plugin#4](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/4) |
| 8 | Document and prepare the supported Janeway plugin release | [FAIR-bioHeader-Tools-Janeway-Plugin#5](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/5) |

Each issue records prerequisites and acceptance evidence. First confirm the target Janeway release, extension points, JATS flavor/version, NPP editorial/file-hosting requirements and DOI deposit route. Then demonstrate one complete standalone FHR fixture before production integration. Staging acceptance, release publication, DOI deposit and production deployment have their own explicit decisions.

## Upstream Janeway review and plugin discovery

**Preferred path:** implement and maintain the plugin in
[FAIR-bioHeader-Tools-Janeway-Plugin](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin)
first, then submit a pinned candidate to the Janeway team through their agreed
official plugin submission/review route, requesting architectural review and
possible inclusion in their [plugin listing](https://janeway.systems/pages/support/plugins/index).
That is a proposed handoff, not an accepted submission or an endorsement. As of
November 29, 2026, we have not identified a documented public third-party plugin
upload or approval process.

The starting route is an integration proposal in the
[Janeway issue tracker](https://github.com/openlibhums/janeway/issues), following
its [contribution guidance](https://github.com/openlibhums/janeway/blob/master/CONTRIBUTING.md).
Ask the maintainers which route they prefer: continued external maintenance,
listing/documentation, a separate plugin contribution, or any necessary core
changes. Do not assume that a plugin must be merged into Janeway core or that a
listing guarantees installation on a hosted service.

An early maintainer-approved process inquiry may clarify the route while this
repository remains a planning scaffold; it is not the formal candidate submission.
Implement and validate the candidate here before that submission. The candidate
handoff should supply the repository and pinned commit, intended workflow,
maintenance contact, tested Janeway/Python/dependency versions, journal and
repository surface coverage, installation/rollback instructions, test evidence
and known limitations. Ask for guidance on hooks, integration conventions and
third-party plugin review requirements. Never substitute planned tests for
executed compatibility evidence.

Upstream feedback, NPP administrator approval and staging installation
([#4](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/4)),
and a supported release
([#5](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/5))
are separate milestones. Zenodo archives an approved release; it does not submit
a plugin to Janeway. CaltechDATA account access is a separate data-deposit matter.
No upstream contact, listing request or installable release is claimed here.

## Bounded worker slice (local validation)

See [docs/worker-slice.md](docs/worker-slice.md) for the versioned contract,
bounded subprocess model, stale-completion rules, and fail-closed publication
posture preserved for later integration.

### Install (local slice only)

```console
python3 -m venv .venv
.venv/bin/pip install -e '.[test]'
# Runtime prerequisite: PyPI fair-bioheaders==0.14.0 lacks bioheaders.npp_report/_engine.
# Install the pinned compatible Tools-Python commit before or with this package:
# .venv/bin/pip install "fair-bioheaders @ git+https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Tools-Python.git@4b877f29222881862e7c653d8c80cb24c430cf3a"
# Optional Rust engine wheel (pinned immutable release):
# .venv/bin/pip install fair-bioheaders-tools==0.1.0
```

The package metadata pins the compatible Tools-Python commit directly because
published `fair-bioheaders==0.14.0` does not provide the required `npp_report`
API. This installs the bounded worker-slice package for local validation only;
it does not install a Janeway plugin into Janeway and does not establish a
supported production runtime matrix.

### Test

```console
BIOHEADERS_ENGINE=rust FHR_REQUIRE_ENGINE=1 .venv/bin/pytest -q
```

Record exact package versions, wheel/artifact identities, backend selection, and
test output outside the source checkout when reporting evidence.

## Development

No supported Janeway plugin installation command or production runtime matrix exists yet. See [discovery issue #1](https://github.com/FAIR-bioHeaders/FAIR-bioHeader-Tools-Janeway-Plugin/issues/1) for the local spike and dependency/version decisions.

Implementation should reuse pinned toolkit capabilities; preserve source bytes and source/context provenance; bound jobs, decompression and parsing; keep confidential review files permission-controlled; disable XML external-entity/network resolution; and test the actual JATS-to-HTML rendering path. Every generated table/report must identify the approved input revision and relevant tool/schema/profile versions.

Contribute through linked PRs with validation evidence and independent review
by another actual model (another family preferred). A human alone merges.
Agents never enable auto-merge, enter a merge queue or substitute a default-branch
push. See [AGENTS.md](AGENTS.md) and [the maintenance audit](docs/ROUND16-MAINTENANCE.md). Do not introduce FH* core fields or claim draft mappings are released as incidental plugin work.

## License and provenance

New project contributions from March 2025 onward use **MPL-2.0**, subject to the historical and third-party exceptions in [LICENSE](LICENSE). Historical USDA-ARS public-domain portions, where present or later imported, retain their existing status within the United States. This does not classify current contributors or this newly authored scaffold as government work.

The license notice and unmodified MPL text are adapted from FAIR-bioHeaders-Tools LICENSE at blob `2e942bbd11cf4b4dfffc28ac1be15945fa6722bf`, retaining the historical USDA notice verbatim. Previously distributed versions retain their existing permissions.

[Janeway](https://github.com/openlibhums/janeway) is licensed under [AGPL-3.0](https://github.com/openlibhums/janeway/blob/master/LICENSE). No Janeway source is bundled in this scaffold, and this repository's license does not relicense Janeway. Future copied/modified upstream files retain their own notices. Distribution or hosting of a combined work must comply with the applicable licenses; record the integration/dependency boundary in issue #1 before adding implementation.

Runtime dependencies for the bounded worker slice are declared in `pyproject.toml`: `fair-bioheaders` (Tools-Python; MPL-2.0 in its upstream repository) and optionally `fair-bioheaders-tools` (Rust engine wheel) when Rust-backed execution is selected/required. This slice uses their installed APIs; it does not vendor them. Operators must comply with the licenses and notices of installed dependencies and any combined deployment.

## References

- [New Prairie Press](https://journals.newprairiepress.org/)
- [Janeway plugin/events/hooks documentation](https://janeway.readthedocs.io/en/v1.7.2/dev/plugins.html)
- [Janeway JATS import documentation](https://janeway.systems/pages/support/plugins/imports-jats)

