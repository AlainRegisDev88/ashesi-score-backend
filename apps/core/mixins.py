import datetime
import decimal
import uuid

from django.db import models, transaction

from .audit import log_action
from .models import AuditLog
from .permissions import ReadOnlyOrStaff, ReadOnlyOrSuperAdmin


def to_json(value):
    if isinstance(value, models.Model):
        return value.pk
    if isinstance(value, (datetime.date, datetime.datetime, datetime.time)):
        return value.isoformat()
    if isinstance(value, (decimal.Decimal, uuid.UUID)):
        return str(value)
    if isinstance(value, (list, tuple, set)) or hasattr(value, "all"):
        items = value.all() if hasattr(value, "all") else value
        return [to_json(item) for item in items]
    return value


class Incoming:
    """Field values a write would produce: request data over the stored record."""

    def __init__(self, instance=None, data=None):
        self.instance = instance
        self.data = data or {}

    def __getattr__(self, name):
        if name in self.data:
            return self.data[name]
        if self.instance is not None:
            return getattr(self.instance, name)
        return None

    def changed(self):
        return set(self.data)


class ScopedWriteMixin:
    """
    Checks the role scope of every write and records it in the AuditLog
    (FR14: every data-entry action is attributable).

    Subclasses implement authorize(incoming, action), raising PermissionDenied
    (core.permissions.require) when the user may not make the change. On an
    update, incoming holds the stored record plus the request data; use
    versions(incoming) to check both, so a record cannot be moved out of the
    user's scope.
    """

    permission_classes = [ReadOnlyOrStaff]
    save_user_field = None  # e.g. "created_by": set from the request user on create
    audit_exclude = {"password"}  # never written to the audit log

    def authorize(self, incoming, action):
        raise NotImplementedError

    @staticmethod
    def versions(incoming):
        """The stored record and the result of the write (just one on create/delete)."""
        if incoming.instance is not None and incoming.data:
            return [Incoming(instance=incoming.instance), incoming]
        return [incoming]

    @property
    def user(self):
        return self.request.user

    def create_instance(self, serializer):
        kwargs = {self.save_user_field: self.user} if self.save_user_field else {}
        return serializer.save(**kwargs)

    def update_instance(self, serializer):
        return serializer.save()

    @transaction.atomic
    def perform_create(self, serializer):
        self.authorize(Incoming(data=serializer.validated_data), "create")
        instance = self.create_instance(serializer)
        serializer.instance = instance
        after = {
            field: to_json(value)
            for field, value in serializer.validated_data.items()
            if field not in self.audit_exclude
        }
        log_action(self.user, AuditLog.Action.CREATE, instance, after=after)

    @transaction.atomic
    def perform_update(self, serializer):
        instance = serializer.instance
        self.authorize(Incoming(instance=instance, data=serializer.validated_data), "update")
        fields = [f for f in serializer.validated_data if f not in self.audit_exclude]
        before = {field: to_json(getattr(instance, field)) for field in fields}
        instance = self.update_instance(serializer)
        after = {field: to_json(getattr(instance, field)) for field in fields}
        log_action(self.user, AuditLog.Action.UPDATE, instance, before=before, after=after)

    @transaction.atomic
    def perform_destroy(self, instance):
        self.authorize(Incoming(instance=instance), "delete")
        log_action(self.user, AuditLog.Action.DELETE, instance)
        instance.delete()


class SuperAdminWriteMixin(ScopedWriteMixin):
    """Public reads; only a Super Admin writes (e.g. teams, players, venues)."""

    permission_classes = [ReadOnlyOrSuperAdmin]

    def authorize(self, incoming, action):
        return None  # the permission class already limits writes to Super Admin
