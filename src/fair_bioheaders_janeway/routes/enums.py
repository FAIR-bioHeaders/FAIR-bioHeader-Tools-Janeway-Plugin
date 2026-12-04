# MPL-2.0
"""Enums/constants for bounded #15 route integration."""

from __future__ import annotations

ROUTE_FORM = "form"
ROUTE_REFERENCE = "reference"
ROUTE_HYBRID = "hybrid"
ROUTE_CHOICES = (
    (ROUTE_FORM, "Janeway form"),
    (ROUTE_REFERENCE, "Existing reference"),
    (ROUTE_HYBRID, "Hybrid external data + form metadata"),
)
ALL_ROUTES = {ROUTE_FORM, ROUTE_REFERENCE, ROUTE_HYBRID}

# Where metadata comes from.
METADATA_SUPPLIED = "supplied"          # provided directly (embedded FH* / detached)
METADATA_EMBEDDED = "embedded"          # embedded in attached FH* file
METADATA_GENERATED = "generated_form"   # generated through Janeway form
METADATA_SOURCE_CHOICES = (
    (METADATA_SUPPLIED, "Supplied metadata"),
    (METADATA_EMBEDDED, "Embedded FH* metadata"),
    (METADATA_GENERATED, "Form-generated metadata"),
)

# How data/file is connected.
CONNECTION_NONE = "none"        # intentionally metadata-only
CONNECTION_LOCAL = "local"      # local uploaded/attached file
CONNECTION_EXTERNAL = "external"  # external DOI/INSDC (selection via #16)
CONNECTION_CHOICES = (
    (CONNECTION_NONE, "No connected file (metadata-only)"),
    (CONNECTION_LOCAL, "Local attached file"),
    (CONNECTION_EXTERNAL, "External reference (#16 exact selection)"),
)

# Verification/evidence status - conservative.
STATUS_PENDING = "pending"
STATUS_PASS = "pass"
STATUS_FAIL = "fail"
STATUS_ERROR = "error"
STATUS_UNSUPPORTED = "unsupported"
STATUS_NOT_RUN = "not-run"  # contract spelling
STATUS_STALE = "stale"
STATUS_INVALIDATED = "invalidated"
CHECK_STATUS_CHOICES = (
    (STATUS_PENDING, "Pending"),
    (STATUS_PASS, "Pass"),
    (STATUS_FAIL, "Fail"),
    (STATUS_ERROR, "Error"),
    (STATUS_UNSUPPORTED, "Unsupported"),
    (STATUS_NOT_RUN, "Not run"),
    (STATUS_STALE, "Stale"),
    (STATUS_INVALIDATED, "Invalidated"),
)

# Publication-gating statuses that block publication when required.
# Accept both not-run (contract) and not_run (defensive legacy) spellings.
BLOCKING_STATUSES = {
    STATUS_PENDING, STATUS_FAIL, STATUS_ERROR, STATUS_UNSUPPORTED,
    STATUS_NOT_RUN, "not_run", STATUS_STALE, STATUS_INVALIDATED,
}

# #16/#17 dependency states
DEPENDENCY_PENDING = "pending_dependency"
DEPENDENCY_UNSUPPORTED = "unsupported"

# The bounded local slice renders the metadata table and its table-derived
# download. The #17 production integration (Janeway rendering, JATS handling,
# release) is still open, so this state is not a production-ready claim.
STATUS_DEMO_AVAILABLE = "demo_available"
