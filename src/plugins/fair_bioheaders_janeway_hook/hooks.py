# MPL-2.0
"""Janeway article sidebar for verified, approved public revisions."""
from __future__ import annotations


def article_sidebar(context, article):
    """Render a public metadata fragment or a non-sensitive unavailable state."""
    try:
        from django.urls import reverse

        from fair_bioheaders_janeway.adapter import janeway_article_to_routesubmission
        from fair_bioheaders_janeway.routes.article import render_article_sidebar_fragment
        from fair_bioheaders_janeway.routes.views import _is_public_revision

        submission, _binding = janeway_article_to_routesubmission(article)
        if not _is_public_revision(article, submission):
            raise ValueError("no approved public revision")
        article_id = getattr(article, "pk", None) or getattr(article, "id", "")
        urls = {
            fmt: reverse("fhj_routes:fh_download", args=[article_id, fmt])
            for fmt in ("yaml", "json", "header")
        }
        return render_article_sidebar_fragment(
            submission,
            yaml_url=urls["yaml"],
            json_url=urls["json"],
            header_url=urls["header"],
        )
    except Exception:
        return (
            '<section class="fh-sidebar fh-sidebar-unavailable" role="status" '
            'aria-label="FAIR bioHeaders metadata">'
            "FAIR bioHeaders metadata is unavailable."
            "</section>"
        )
