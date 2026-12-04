# MPL-2.0
from __future__ import annotations

import atexit
import hashlib
import os
import sys
import tempfile
from pathlib import Path

import pytest

# For local development only: allow running from source checkout when package
# is not installed. CI/genuine installed-package runs should install the wheel
# and run outside the source checkout.
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
try:
    import fair_bioheaders_janeway  # noqa: F401
except Exception:
    if str(SRC) not in sys.path:
        sys.path.insert(0, str(SRC))


# A session-scoped host attachment root for the tests. The host store keeps
# attachments under this directory; no test may read a path outside it.
ATTACHMENT_ROOT = tempfile.TemporaryDirectory(prefix="fhj-attachments-")
atexit.register(ATTACHMENT_ROOT.cleanup)


def register_attachment(
    path,
    *,
    owner=None,
    reference=None,
    actor_id="u1",
    media_type="",
    host_object_id="",
    surface="journal",
):
    """Register a file with the host attachment store.

    This is the host's ingestion step: the bytes are copied into the
    server-controlled store and the plugin is given only the namespace and the
    reference. Tests use it in place of handing the plugin a filesystem path.
    The host identity of the submission is part of the registration, so a
    namespace cannot be reused for another submission.
    """
    from fair_bioheaders_janeway.routes.storage import (
        get_attachment_store,
        host_submission_key,
    )

    store = get_attachment_store()
    owner = owner or store.new_owner()
    name = Path(path).name
    reference = reference or name
    attachment = store.register(
        owner=owner,
        reference=reference,
        actor_id=actor_id,
        submission_key=host_submission_key(surface, host_object_id or "test-submission"),
        upload_path=str(path),
        filename=name,
        media_type=media_type,
    )
    return owner, reference, attachment


def replace_attachment(
    owner,
    reference,
    path,
    *,
    actor_id="u1",
    host_object_id="",
    surface="journal",
):
    """Replace the bytes stored under an existing reference.

    This is how a host replaces an attachment revision. The submission stays
    bound to the bytes it captured, so the replacement must be detected. The
    replacement keeps the host submission the attachment was registered for.
    """
    from fair_bioheaders_janeway.routes.storage import (
        get_attachment_store,
        host_submission_key,
    )

    store = get_attachment_store()
    return store.register(
        owner=owner,
        reference=reference,
        actor_id=actor_id,
        submission_key=host_submission_key(surface, host_object_id or "test-submission"),
        upload_path=str(path),
        filename=Path(path).name,
    )


def pytest_configure(config):
    config.addinivalue_line("markers", "contract: pure contract tests (no installed backend required)")
    config.addinivalue_line("markers", "integration: installed Tools-Python/engine integration tests")
    config.addinivalue_line("markers", "django_db: django database access")

    # Configure Django for route integration tests (bounded #15 slice).
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tests.dj_settings")
    try:
        import django
        from django.conf import settings
        if not settings.configured:
            settings.configure(
                SECRET_KEY="test-secret-not-for-production",
                INSTALLED_APPS=[
                    "django.contrib.contenttypes",
                    "django.contrib.auth",
                    "django.contrib.sessions",
                    "fair_bioheaders_janeway.routes.apps.FHJRoutesConfig",
                ],
                DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}},
                MIDDLEWARE=[
                    "django.contrib.sessions.middleware.SessionMiddleware",
                    "django.contrib.auth.middleware.AuthenticationMiddleware",
                ],
                USE_TZ=True,
                DEFAULT_AUTO_FIELD="django.db.models.BigAutoField",
                FHJ_ENABLE_FORM_ROUTE=False,
                FHJ_ENABLE_REFERENCE_ROUTE=False,
                FHJ_ENABLE_HYBRID_ROUTE=False,
                FHJ_ATTACHMENT_ROOT=ATTACHMENT_ROOT.name,
            )
        django.setup()
    except Exception:
        # Allow contract-only environments without Django installed.
        pass



def _sha512_256(text: str) -> str:
    import base64

    return base64.b64encode(hashlib.new("sha512_256", text.encode("utf-8")).digest()).decode("ascii")


def make_valid_fhr_fasta(path: Path, *, genome: str = "Testus synthetica") -> Path:
    """Create a small synthetic valid FHR FASTA (v0.8.0 / schema 2.1)."""
    body = ">chr1\nACGTACGT\n"
    header_lines = [
        ";~schema: https://w3id.org/fair-bioheaders/fhr/v0.8.0",
        ";~schemaVersion: '2.1'",
        f";~genome: {genome}",
        ";~genomeSynonym:",
        ";~- TSYN1",
        ";~taxon:",
        ";~  name: Testus synthetica",
        ";~  uri: https://identifiers.org/taxonomy:0001",
        ";~version: '1'",
        ";~metadataAuthor:",
        ";~- name: Test Author",
        ";~  uri: https://orcid.org/0000-0002-1825-0097",
        ";~assemblyAuthor:",
        ";~- name: Test Assembler",
        ";~dateCreated: '2026-11-30'",
        ";~masking: not-masked",
        ";~vitalStats:",
        ";~  N50: 8",
        ";~  L50: 1",
        ";~  L90: 1",
        ";~  totalBasePairs: 8",
        ";~  numberContigs: 1",
        ";~  numberScaffolds: 1",
        ";~  N90: 8",
        ";~  scaffoldN50: 8",
        ";~  scaffoldN90: 8",
        ";~  scaffoldL50: 1",
        ";~  scaffoldL90: 1",
        ";~  gcContent: 50.0",
    ]
    text = "\n".join(header_lines) + "\n" + body
    chk = _sha512_256(text)
    out = []
    for line in text.splitlines(True):
        out.append(line)
        if line.startswith(";~schema:"):
            out.append(f";~checksum: {chk}\n")
    path.write_text("".join(out), encoding="utf-8")
    return path


def make_integrity_bad_fhr_fasta(path: Path) -> Path:
    make_valid_fhr_fasta(path)
    text = path.read_text(encoding="utf-8")
    # Tamper payload without updating checksum.
    path.write_text(text.replace("ACGTACGT", "ACGTACGA"), encoding="utf-8")
    return path


@pytest.fixture
def valid_fhr(tmp_path: Path) -> Path:
    return make_valid_fhr_fasta(tmp_path / "valid.fhr.fasta")


@pytest.fixture
def bad_integrity_fhr(tmp_path: Path) -> Path:
    return make_integrity_bad_fhr_fasta(tmp_path / "bad-integrity.fhr.fasta")
