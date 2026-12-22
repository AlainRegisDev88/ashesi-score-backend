"""
Role rules from the SRD (section 3), Data Model v2.0 (section 8) and the
v3.0 Addendum (12.1):

* Super Admin: everything, across all sports.
* Admin (one sport): competitions and matches of their sport, plus every
  Reporter power for any match of that sport.
* Reporter (one sport): live data entry only on matches they are assigned to.
* A FINISHED match can only be changed by a Super Admin.
"""

from rest_framework.permissions import SAFE_METHODS, BasePermission


def is_super_admin(user):
    return bool(user and user.is_authenticated and user.is_active and user.role == "SUPER_ADMIN")


def is_admin_of(user, sport_id):
    if is_super_admin(user):
        return True
    return bool(
        user and user.is_authenticated and user.is_active
        and user.role == "ADMIN" and user.sport_id == sport_id
    )


def is_staff_of(user, sport_id):
    """Admin or Reporter of this sport, or Super Admin."""
    if is_super_admin(user):
        return True
    return bool(
        user and user.is_authenticated and user.is_active
        and user.role in ("ADMIN", "REPORTER") and user.sport_id == sport_id
    )


def can_report_match(user, match):
    """Live data entry (clock, events, lineups, score) on this match."""
    if is_super_admin(user):
        return True
    if match.status == "FINISHED":
        return False
    if is_admin_of(user, match.sport_id):
        return True
    return bool(
        user and user.is_authenticated and user.is_active
        and user.role == "REPORTER" and user.sport_id == match.sport_id
        and match.reporters.filter(user=user).exists()
    )


class IsSuperAdmin(BasePermission):
    def has_permission(self, request, view):
        return is_super_admin(request.user)


class ReadOnlyOrSuperAdmin(BasePermission):
    """Public read; writes only by Super Admin (sports, teams, players, venues...)."""

    def has_permission(self, request, view):
        return request.method in SAFE_METHODS or is_super_admin(request.user)


class ReadOnlyOrSportStaff(BasePermission):
    """Public read; writes need a logged-in Admin/Reporter/Super Admin.

    Fine-grained scope checks (which sport, which object) happen in the view
    or serializer, because they depend on the submitted data.
    """

    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return True
        user = request.user
        return bool(user and user.is_authenticated and user.is_active
                    and user.role in ("SUPER_ADMIN", "ADMIN", "REPORTER"))


class SportScopedWriteMixin:
    """Admins write only inside their sport; Super Admin writes anywhere.

    Subclasses implement sport_id_for(validated_data, instance) returning the
    sport the object belongs to (after the change).
    """

    def sport_id_for(self, data, instance=None):
        raise NotImplementedError

    def check_sport_scope(self, sport_id):
        from rest_framework.exceptions import PermissionDenied

        if not is_admin_of(self.request.user, sport_id):
            raise PermissionDenied("You can only manage records of your own sport.")

    def perform_create(self, serializer):
        self.check_sport_scope(self.sport_id_for(serializer.validated_data))
        super().perform_create(serializer)

    def perform_update(self, serializer):
        self.check_sport_scope(self.sport_id_for({}, serializer.instance))
        self.check_sport_scope(self.sport_id_for(serializer.validated_data, serializer.instance))
        super().perform_update(serializer)

    def perform_destroy(self, instance):
        self.check_sport_scope(self.sport_id_for({}, instance))
        super().perform_destroy(instance)
