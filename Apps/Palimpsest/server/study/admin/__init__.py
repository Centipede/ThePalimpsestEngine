"""
Django admin for the study side, split by subject.

Same reasoning as vault/admin: registered so the owner can look at a row at
/django-admin/, not because the admin is the interface -- the Vue app owns every
screen a reader uses, and /admin is its route.

Two choices repeat and both are load-bearing. `raw_id_fields` on every pointer
into the library, because a select widget over LSContent or Page would try to
render the whole table and the page would never finish. `list_select_related`
wherever a changelist column crosses a relation, because that is the one place an
N+1 stays invisible until the page is opened on real data.

The references are inlines on their parents rather than models of their own: a
reference read apart from the note it belongs to says nothing.

This file imports for the side effect; nothing here is meant to be imported from.
"""

from study.admin import annotations  # noqa: F401
from study.admin import conversations  # noqa: F401
from study.admin import notes  # noqa: F401
from study.admin import questions  # noqa: F401
