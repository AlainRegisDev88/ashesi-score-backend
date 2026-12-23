from django.utils.dateparse import parse_date
from rest_framework.exceptions import ValidationError


def int_param(params, key, default=None, maximum=None):
    """A whole number from the query string; anything else is a 400, not a server error."""
    value = params.get(key)
    if not value:
        return default
    try:
        number = int(value)
    except ValueError:
        number = -1
    if number < 0:
        raise ValidationError({key: "Use a whole number."})
    return number if maximum is None else min(number, maximum)


def date_param(params, key):
    """A YYYY-MM-DD date from the query string, or None when it isn't given."""
    value = params.get(key)
    if not value:
        return None
    try:
        day = parse_date(value)
    except ValueError:  # well formed but impossible, like 2026-02-31
        day = None
    if day is None:
        raise ValidationError({key: "Use YYYY-MM-DD."})
    return day


class SportParamMixin:
    """Lets list endpoints filter by ?sport=<id or slug>."""

    sport_lookup = "sport"

    def filter_by_sport(self, queryset):
        value = self.request.query_params.get("sport")
        if not value:
            return queryset
        if value.isdecimal():
            return queryset.filter(**{f"{self.sport_lookup}_id": int(value)})
        return queryset.filter(**{f"{self.sport_lookup}__slug": value})
