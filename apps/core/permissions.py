"""
Role rules from the SRD (section 3, FR13) and Data Model v2 section 8, as
amended by the v3.0 Addendum (12.1):

- Public: read-only, no login.
- Super Admin: everything, including sports, teams, players, managers,
  squads, venues, users, ranking-rule templates and all-sport news, and the
  only role that may edit a FINISHED match.
- Admin (one sport): competitions and matches of their sport, reporter
  assignment, plus every Reporter power for any match of that sport.
- Reporter (one sport): events, lineups, the clock and match status, only on
  matches they are assigned to; news and awards for their sport.
"""

from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import SAFE_METHODS, BasePermission

SUPER_ADMIN = "SUPER_ADMIN"
ADMIN = "ADMIN"
REPORTER = "REPORTER"


def _active(user):
    return bool(user and user.is_authenticated and user.is_active)


def is_super_admin(user):
    return _active(user) and user.role == SUPER_ADMIN


def is_staff_member(user):
    return _active(user) and user.role in (SUPER_ADMIN, ADMIN, REPORTER)


def _sport_id(sport):
    return getattr(sport, "pk", sport)


def is_sport_admin(user, sport):
    """Super Admin, or the Admin of this sport."""
    if is_super_admin(user):
        return True
    return _active(user) and user.role == ADMIN and user.sport_id == _sport_id(sport)


def is_sport_member(user, sport):
    """Super Admin, or an Admin/Reporter of this sport (news and awards)."""
    if is_super_admin(user):
        return True
    return (
        _active(user)
        and user.role in (ADMIN, REPORTER)
        and user.sport_id == _sport_id(sport)
    )


def can_report_match(user, match):
    """Super Admin, the sport's Admin, or a Reporter assigned to the match."""
    if is_sport_admin(user, match.sport_id):
        return True
    return (
        _active(user)
        and user.role == REPORTER
        and user.sport_id == match.sport_id
        and match.reporters.filter(user=user).exists()
    )


def require(condition, message):
    if not condition:
        raise PermissionDenied(message)


class IsSuperAdmin(BasePermission):
    message = "Only a Super Admin can do this."

    def has_permission(self, request, view):
        return is_super_admin(request.user)


class ReadOnlyOrSuperAdmin(BasePermission):
    message = "Only a Super Admin can change this."

    def has_permission(self, request, view):
        return request.method in SAFE_METHODS or is_super_admin(request.user)


class ReadOnlyOrStaff(BasePermission):
    """
    Anyone may read; any staff member may attempt a write. The viewset then
    checks the sport/match scope of the specific record (see ScopedWriteMixin).
    """

    message = "Log in with a staff account to change data."

    def has_permission(self, request, view):
        return request.method in SAFE_METHODS or is_staff_member(request.user)
