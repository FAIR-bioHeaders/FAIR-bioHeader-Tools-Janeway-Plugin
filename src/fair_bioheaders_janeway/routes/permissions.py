# MPL-2.0
"""Server-side permission checks for #15 route integration."""

from __future__ import annotations

from dataclasses import dataclass


class RoutePermissionError(PermissionError):
    """Base permission/enforcement error."""


class RouteDisabled(RoutePermissionError):
    def __init__(self, route: str):
        super().__init__(f"Route '{route}' is disabled by server settings")
        self.route = route


class RoutePermissionDenied(RoutePermissionError):
    def __init__(self, action: str, route: str | None = None):
        detail = f" for route '{route}'" if route else ""
        super().__init__(f"Permission denied: {action}{detail}")
        self.action = action
        self.route = route


# Permission codenames (Django-style). Host integration may map these to Janeway roles.
PERM_SUBMIT_FORM = "fhj_submit_form"
PERM_SUBMIT_REFERENCE = "fhj_submit_reference"
PERM_SUBMIT_HYBRID = "fhj_submit_hybrid"
PERM_MANAGE_VERIFICATION = "fhj_manage_verification"
PERM_VIEW_EVIDENCE = "fhj_view_evidence"

ROUTE_SUBMIT_PERMS = {
    "form": PERM_SUBMIT_FORM,
    "reference": PERM_SUBMIT_REFERENCE,
    "hybrid": PERM_SUBMIT_HYBRID,
}


@dataclass(frozen=True)
class Actor:
    """Minimal actor for server-side checks (Django user or test double)."""

    user_id: str
    is_authenticated: bool = True
    permissions: frozenset[str] = frozenset()
    is_staff: bool = False

    def has_perm(self, perm: str) -> bool:
        return self.is_staff or perm in self.permissions


def require_authenticated(actor: Actor) -> None:
    if not actor.is_authenticated:
        raise RoutePermissionDenied("authentication required")


def require_perm(actor: Actor, perm: str, *, route: str | None = None) -> None:
    require_authenticated(actor)
    if not actor.has_perm(perm):
        raise RoutePermissionDenied(f"missing permission {perm}", route=route)


def require_route_submit_permission(actor: Actor, route: str) -> None:
    perm = ROUTE_SUBMIT_PERMS.get(route)
    if perm is None:
        raise RoutePermissionDenied("unknown route submit action", route=route)
    require_perm(actor, perm, route=route)
