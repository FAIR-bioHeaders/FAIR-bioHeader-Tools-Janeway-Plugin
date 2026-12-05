# MPL-2.0
"""Janeway `article_sidebar` hook. Renders the FH* microdata table + bound
download via my shared Rust renderer when a bound approved `RouteSubmission`
exists; **never silently renders nothing for a valid approved fixture**."""
from __future__ import annotations

def article_sidebar(context, article):
    """OLH passes `article`. Map Janeway Article -> my RouteSubmission via
    adapter; render `render_article_html`. Raises on a valid approved fixture
    with no rendered output (no silent empty render)."""
    from fair_bioheaders_janeway.adapter import janeway_article_to_routesubmission
    from fair_bioheaders_janeway.routes.article import render_article_html

    submission, _binding = janeway_article_to_routesubmission(article)
    html = render_article_html(submission)
    if not html.strip():
        raise RuntimeError(
            "fair_bioheaders article_sidebar rendered nothing for a valid "
            "approved fixture"
        )
    return html
