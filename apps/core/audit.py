"""Helpers for writing AuditLog rows."""

import json

from django.core.serializers.json import DjangoJSONEncoder
from django.forms.models import model_to_dict

from .models import AuditLog


def snapshot(instance):
    """A JSON-safe dict of a model instance's concrete fields."""
    if instance is None:
        return None
    data = model_to_dict(instance, fields=[f.name for f in instance._meta.concrete_fields])
    return json.loads(json.dumps(data, cls=DjangoJSONEncoder))


def log_action(user, action, instance, before=None, after=None):
    return AuditLog.objects.create(
        user=user,
        action=action,
        entity_type=instance.__class__.__name__,
        entity_id=instance.pk,
        changes={"before": before, "after": after},
    )


class AuditedViewSetMixin:
    """Records CREATE / UPDATE / DELETE for standard ModelViewSet writes."""

    def perform_create(self, serializer):
        instance = serializer.save()
        log_action(self.request.user, AuditLog.Action.CREATE, instance, after=snapshot(instance))

    def perform_update(self, serializer):
        before = snapshot(serializer.instance)
        instance = serializer.save()
        log_action(
            self.request.user, AuditLog.Action.UPDATE, instance,
            before=before, after=snapshot(instance),
        )

    def perform_destroy(self, instance):
        before = snapshot(instance)
        pk = instance.pk
        instance.delete()
        instance.pk = pk
        log_action(self.request.user, AuditLog.Action.DELETE, instance, before=before)
