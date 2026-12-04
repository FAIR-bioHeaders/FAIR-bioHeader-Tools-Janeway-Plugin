# MPL-2.0
"""Server-side route capability settings for #15.

Settings are independently enabled. Defaults are conservative (disabled) so
enabling a route is an explicit deployment decision. Server-side enforcement
must use these helpers; UI hiding alone is insufficient.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.conf import settings as django_settings

from .enums import ALL_ROUTES, ROUTE_FORM, ROUTE_HYBRID, ROUTE_REFERENCE


@dataclass(frozen=True)
class RouteCapabilities:
    form: bool
    reference: bool
    hybrid: bool

    def enabled(self, route: str) -> bool:
        mapping = {
            ROUTE_FORM: self.form,
            ROUTE_REFERENCE: self.reference,
            ROUTE_HYBRID: self.hybrid,
        }
        if route not in mapping:
            raise ValueError(f"unknown route: {route}")
        return mapping[route]

    def as_dict(self) -> dict[str, bool]:
        return {ROUTE_FORM: self.form, ROUTE_REFERENCE: self.reference, ROUTE_HYBRID: self.hybrid}


def get_route_capabilities() -> RouteCapabilities:
    """Read independently enabled route capabilities from Django settings."""
    return RouteCapabilities(
        form=bool(getattr(django_settings, "FHJ_ENABLE_FORM_ROUTE", False)),
        reference=bool(getattr(django_settings, "FHJ_ENABLE_REFERENCE_ROUTE", False)),
        hybrid=bool(getattr(django_settings, "FHJ_ENABLE_HYBRID_ROUTE", False)),
    )


def route_enabled(route: str) -> bool:
    return get_route_capabilities().enabled(route)


def require_route_enabled(route: str) -> None:
    if route not in ALL_ROUTES:
        raise ValueError(f"unknown route: {route}")
    if not route_enabled(route):
        from .permissions import RouteDisabled

        raise RouteDisabled(route)
