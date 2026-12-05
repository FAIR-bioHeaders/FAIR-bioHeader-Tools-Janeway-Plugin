# Reproducible installed-plugin host test + install instructions

## Install (isolated; no source checkout on PYTHONPATH; no silent fallback)
```sh
# Janeway v1.8.4 e24b23bd + PostgreSQL 15.20 + sandbox (see issue-review/.../README.md)
# Janeway venv (Python 3.12):
python -m pip install --only-binary :all: "fair-bioheaders-tools==0.5.0"     # verify sha256 vs core-v0.5.0 SHA256SUMS (#25)
python -m pip install "fair-bioheaders @ git+https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Tools-Python.git@598d3a90e993ba9253ac7744524a04b970110f55"
python -m pip install <plugin-wheel> --no-deps                                # this plugin, built wheel; NOT editable
# register native hook (already in `src/plugins/fair_bioheaders_janeway_hook`):
#   add to INSTALLED_APPS: "fair_bioheaders_janeway.routes"
#   utils.models.Plugin.objects.get_or_create(name='fair_bioheaders_janeway_hook', defaults={'enabled': True})
#   ./manage migrate ; ./manage check
# include fair_bioheaders_janeway.routes.urls in journal urls
# settings: FHJ_ATTACHMENT_ROOT=<server-controlled dir>; BIOHEADERS_ENGINE=rust; FHR_REQUIRE_ENGINE=1
# restart ./manage runserver ...
```

## Run host test (real Janeway HTTP + installed plugin; not a source-tree import)
```sh
JANEWAY_HOST_TEST=1 FHR_FIXTURE=/path/synthetic_embedded_fhr_stamped.fa JOURNAL=fh-test \
  python -m pytest tests/routes/test_janeway_article_sidebar_host.py
```
The test **fails if the hook silently renders nothing** for a valid approved fixture; checks `article_sidebar`, rendered `itemscope`, rendered-table→Rust `microdata_export`, engine `0.5.0`/ABI `0.5`, original attachment bytes intact.

## Real-HTTP evidence (this sandbox)
native `/fh-test/article/id/1` `200` + `itemscope` + `fh-metadata` + downloads; `fh-approve` editor `200`, author `403`, unauthorized `403`; `fh-download/header` `200` + `Content-Disposition` + checksum; stale/invalidated `403`; late job can't restore; fresh re-verify + approve + render + download. Route `/fh-test/fh-download/article/<id>/fh-download/<fmt>`, `/fh-test/fh-download/article/<id>/fh-approve`. Janeway OLH theme; `article_sidebar`. 

Janeway **v1.8.4 `e24b23bd`**; PostgreSQL **15.20**; `fair-bioheaders-janeway 0.0.1.dev0`; `fair-bioheaders-tools==0.5.0` ABI `0.5`; `fair-bioheaders@598d3a9`; bundle `fhb-e4069b5663d5922e`; fixture sha256 `3144d4ce5aaf533ffbe4899b2cf4c4f41edfc26029d8441c1a07ddbbd417e30c`; FHR checksum `cc2t2rczeW1j+RDCCpSviED60BZVlmuA4H0vHSHebHA=`. Native HTML; no Q3b/release.
