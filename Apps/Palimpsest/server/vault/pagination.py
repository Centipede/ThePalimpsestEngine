"""
Pagination only when the client asks for it.

The project default already behaves this way -- settings.py leaves PAGE_SIZE
unset, so `default_limit` is None, `paginate_queryset` returns None before it
looks at anything else, and a list response is a bare JSON array, which is the
contract the Vue stores depend on.

This class adds the one thing the default lacks: **a ceiling**. The identity and
candidate lists are the two that a client can ask to page, and `?limit=100000`
on either is a request to serialize every proposal in the corpus with its
nested context. 500 is the most that is ever useful.

A consequence worth knowing at the call site: `?offset=` on its own does nothing
at all, because the limit is read first. A caller must always send `limit`
alongside `offset`.
"""

from rest_framework.pagination import LimitOffsetPagination


class OptInLimitOffsetPagination(LimitOffsetPagination):
    default_limit = None
    max_limit = 500
