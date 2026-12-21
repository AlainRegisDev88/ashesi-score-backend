from rest_framework import serializers

from .models import AuditLog


class AuditLogSerializer(serializers.ModelSerializer):
    user_email = serializers.EmailField(source="user.email", read_only=True)

    class Meta:
        model = AuditLog
        fields = ["id", "user", "user_email", "action", "entity_type", "entity_id", "changes", "created_at"]
        read_only_fields = fields


def current_value(serializer, attrs, name):
    """A field's incoming value, falling back to the instance on partial updates."""
    if name in attrs:
        return attrs[name]
    if serializer.instance is not None:
        return getattr(serializer.instance, name)
    return None
