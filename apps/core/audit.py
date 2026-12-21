from .models import AuditLog


def log_action(user, action, instance, before=None, after=None):
    """Write one AuditLog row for a change made through the app."""
    changes = {}
    if before is not None:
        changes["before"] = before
    if after is not None:
        changes["after"] = after
    return AuditLog.objects.create(
        user=user,
        action=action,
        entity_type=instance._meta.label,
        entity_id=instance.pk,
        changes=changes,
    )
