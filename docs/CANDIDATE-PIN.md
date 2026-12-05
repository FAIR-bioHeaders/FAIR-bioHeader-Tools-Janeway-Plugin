# Candidate pin: published engine 0.5.0 + source toolkit/plugin

This documents the **repeatable, explicit candidate installation** path that
reproduces the installed-artifact acceptance measured on Tools #244 / plugin
#17. It changes **no runtime behavior**; it pins identities and documents a
fresh-environment invocation. No release is published; no source-built engine
is substituted while claiming published-wheel validation.

## Two installation modes (distinct)

**A. Normal released-package installation.** The fully *released* form would be
`pip install fair-bioheaders-tools==0.5.0 fair-bioheaders==X
fair-bioheaders-janeway==Y`. `fair-bioheaders-tools` 0.5.0 IS published
(`core-v0.5.0`, PyPI, ABI 0.5). **But no published `fair-bioheaders` toolkit
release carries `_engine.REQUIRED_ABI="0.5"` + `microdata_export` routing:
published `fair-bioheaders` 0.14.0 lacks `_engine`.** Therefore mode A is **not
yet a fully published compatible pair**; it needs a separate released toolkit.
**Naming that release is David's exact decision; not selected/published here.**

**B. Source candidate installation (this PR's pinned candidate).** Engine from
the **published wheel** (`fair-bioheaders-tools==0.5.0`, NOT source-built); the
**toolkit** `fair-bioheaders @ git+…@598d3a9…` source revision; the **plugin**
built as a **wheel** from `@<plugin-commit>`. Not "ordinary released-package
installation"; not a fully published compatible pair.

## Exact compatible identities

| Component | Identity |
| --- | --- |
| Engine wheel | `fair_bioheaders_tools-0.5.0-cp39-abi3-macosx_11_0_arm64.whl`; **sha256 `868b03a9e7a6824af80d344011a2f47aec64c40237352de1c99899701d53b42e`**; `fair-bioheaders-tools` **0.5.0**; `core-v0.5.0` |
| Engine ABI | **ABI 0.5**; `_native`; `engine_version 0.5.0`; `abi_version 0.5` |
| Toolkit | `fair-bioheaders` **0.14.0**; `_engine.REQUIRED_ABI="0.5"`; `output_microdata`/`npp_report`; `fair-bioheaders` toolkit name (not engine); `@598d3a90e993ba9253ac7744524a04b970110f55` |
| Plugin | `fair-bioheaders-janeway` **0.0.1.dev0**; built wheel; `@<plugin-commit>` |
| Bundle | `bundle_id fhb-e4069b5663d5922e`; `bundle_manifest_sha256 e4069b5663d5922eb8e4cbe76bff09300fd4cd9a8390776ff36e61d49d14724b`; `spec_commit 72cb46b98160ecc7a7f20ef579a6879d5030c40b`; `profile python` `19ccc185793fec3b76917253d1d8ab8f250976866c1562d0384ba20df1e9b260` |
| Table-derived route | `microdata_export` (Rust, FHR); `microdata_embed` tested not routed; **no silent Python fallback**; `fmt=header` preserved |

**Not ABI 0.6** (no ABI-0.6 selection; current engine ABI 0.5). No fully
published compatible pair; no release/deployment.

## Platform availability (inspected, `core-v0.5.0`)

Engine wheels published: `cp39-abi3` macOS (`macosx_10_12_x86_64`,
`macosx_11_0_arm64`), `manylinux_2_28_{x86_64,aarch64}`, `musllinux_1_2_*`,
`win_amd64`, `.tar.gz`. Binary-only install uses `--only-binary :all:`. **Not**
evidence for any untested platform; only macOS-arm64 was executed locally; CI
runs the Linux `manylinux` engine here, **musl is a published wheel but not a
lane exercised by Ubuntu CI**; do not substitute source-built engine while
claiming published-wheel validation. `.tar.gz` (sdist) is published but NOT
used (binary-only).

## Clean fresh-environment invocation (candidate mode B)

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
# exact compatible ABI 0.5 toolkit revision (source candidate, NOT published toolkit)
python -m pip install "fair-bioheaders @ git+https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Tools-Python.git@598d3a90e993ba9253ac7744524a04b970110f55"
# PUBLISHED engine wheel; BINARY-ONLY; DOWNLOAD FIRST, verify sha256 vs release
# SHA256SUMS BEFORE install; propagate manifest/download failures; require
# exactly one wheel-basename entry + valid sha256; reject missing/mismatched.
# Runnable OUTSIDE any checkout. Uses the shipped, reproducible script:
scripts/verify_engine_wheel.sh 0.5.0 /tmp/eng python
# (3rd arg = python interpreter; uses `python -m pip`; or run `python -m pip install ...` per CI)
# which executes check_wheel_sha256.sh. No sdist, no source engine, no fallback.
# plugin as a WHEEL (not source tree), then tests:
python -m pip install --upgrade pip build
# Build from a REAL checkout at the selected commit (not a literal placeholder).
# Substitute the actual path + commit of your checkout:
PLUGIN_CHECKOUT=/path/to/plugin-checkout   # a real git checkout
PLUGIN_COMMIT=<commit>                      # e.g. the pinned revision
git -C "$PLUGIN_CHECKOUT" checkout "$PLUGIN_COMMIT"
python -m build --wheel --outdir dist "$PLUGIN_CHECKOUT"
python -m pip install dist/fair_bioheaders_janeway-*.whl --no-deps
python -m pip install "Django>=4.2,<6.0" "pytest>=7,<10" "pytest-django>=4.8,<5"
# Run tests OUTSIDE that checkout; nothing on PYTHONPATH from a source checkout;
# copy tests to a temp dir and run against installed site-packages:
TESTDIR=$(mktemp -d); cp -R "$PLUGIN_CHECKOUT/tests" "$TESTDIR/tests"; cd "$TESTDIR"
python -m pytest tests
```

**No silent fallback:** if `fair_bioheaders_tools`/`microdata_export` is absent,
`ArticleRenderError`, never `input_microdata`+`output_*`. **No source-built
engine while claiming published-wheel validation.** Failures preserved
(nonempty required tests; no skipped/missing pass).

Agent: Victoria | Model: Seaglass Alpha Free alias; actual GLM-5.3/GLM-5.3-Flash per system/operator; family not inferable from alias; Z.ai family per operator | Family: Z.ai
