"""
Query-parameter filters shared by more than one viewset.
"""

from django.db.models import Q


def filter_queryset_by_facet(queryset, raw, field="of_facet"):
    """
    `?of_facet=3` | `?of_facet=person` | `?of_facet=3,places` -- ids and machine
    names, mixable.

    The work area groups by facet and holds machine names rather than pks, so
    both are accepted. Singular and plural both match, because the frontend uses
    the plural as a group key and the singular as a label.

    `field` is a forward FK on every model this is used with -- single-valued, no
    fan-out -- so it is safe to filter directly without disturbing an aggregate
    hanging off the same row.
    """
    tokens = [token.strip() for token in (raw or "").split(",") if token.strip()]
    if not tokens:
        return queryset

    ids = [int(token) for token in tokens if token.isdigit()]
    names = [token for token in tokens if not token.isdigit()]

    match = Q()
    if ids:
        match |= Q(**{f"{field}_id__in": ids})
    if names:
        match |= Q(**{f"{field}__machine_name_singular__in": names}) | Q(
            **{f"{field}__machine_name_plural__in": names}
        )
    return queryset.filter(match)
