class SportParamMixin:
    """Lets list endpoints filter by ?sport=<id or slug>."""

    sport_lookup = "sport"

    def filter_by_sport(self, queryset):
        value = self.request.query_params.get("sport")
        if not value:
            return queryset
        if value.isdigit():
            return queryset.filter(**{f"{self.sport_lookup}_id": int(value)})
        return queryset.filter(**{f"{self.sport_lookup}__slug": value})
