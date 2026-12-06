# Janeway article sidebar host test

Use a dedicated, seeded Janeway v1.8.4 sandbox with PostgreSQL, a published fixture article, and a separate editor account authorized for that article. The editor must have evidence access for the download. The test uses Django’s HTTP test client, Janeway middleware, the registered sidebar hook, and the installed worker. It requests the native article twice and follows the JSON download link from each response.

Install the plugin wheel, its pinned toolkit dependency, and the published `fair-bioheaders-tools==0.5.0` engine in the host environment. Add `fair_bioheaders_janeway.routes` to installed apps. Make the installed hook discoverable by Janeway’s plugin loader under `plugins/fair_bioheaders_janeway_hook`, enable its Plugin row, and include its URLs in the host URLconf. Run the host migrations and system check. Keep the plugin source checkout off PYTHONPATH.

Load the sandbox’s usual Janeway settings, database configuration, and host Python paths. From this repository run:

```sh
JANEWAY_HOST_TEST=1 JOURNAL=fh-test \
  JANEWAY_TEST_EDITOR="$EDITOR_ACCOUNT_EMAIL" \
  FHR_FIXTURE=/path/to/synthetic_embedded_fhr_stamped.fa \
  python -m pytest -p no:django host_tests/test_janeway_article_sidebar_host.py
```

The fixture uses a temporary attachment store and a database transaction that rolls back the test’s changes. The host must allow creation of a temporary carrier file in the article’s storage directory. Ordinary CI collects the contract and route tests under `tests/`. The host suite requires separate execution against the configured sandbox.

For an acceptance receipt, record the tested commit, wheel SHA-256, installed module paths, Janeway and engine versions, and the host test result. Earlier sandbox observations on this PR predate the revision-bound download URL and revised authorization checks.
