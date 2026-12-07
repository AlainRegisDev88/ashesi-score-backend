"""Checks shared by the sport, competition and match forms."""

SET_FIELDS = ("set_points_target", "deciding_set_points_target", "set_win_margin")


def set_rule_errors(uses_sets, get, sport_name="This sport"):
    """Errors for the match rules block. get(field) returns the value that will be saved."""
    errors = {}
    if uses_sets:
        if not get("set_points_target"):
            errors["set_points_target"] = "Required for a set-based sport."
        count = get("period_count")
        if count and count % 2 == 0:
            errors["period_count"] = "Use an odd number of sets (best of 3, best of 5)."
        for field, label in (("extra_time_enabled", "extra time"), ("shootout_enabled", "shootouts"),
                             ("has_stoppage_time", "stoppage time")):
            if get(field):
                errors[field] = f"Set-based sports have no {label}."
    else:
        for field in SET_FIELDS:
            if get(field) is not None:
                errors[field] = f"{sport_name} isn't set-based; leave this empty."
    return errors


def effective(attrs, instance, source=None):
    """Value the form will save: the request, else the current row, else the source defaults."""
    def get(field):
        if field in attrs:
            return attrs[field]
        if instance is not None:
            return getattr(instance, field, None)
        return getattr(source, field, None) if source is not None else None
    return get
