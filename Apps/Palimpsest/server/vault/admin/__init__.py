"""
Django admin for the library, split by subject.

Registered because someone needs to look at a row, not because the admin is the
interface: the Vue app owns every screen a reader or a curator uses, and /admin
is its route. Django's is at /django-admin/ and is for the owner, looking into
what the pipeline produced.

So the choices in here are deliberately narrow, and two of them are load-bearing
rather than cosmetic:

  * `raw_id_fields` wherever the FK target is a table with hundreds of thousands
    of rows. A select widget over TSBlockElement would try to render all of them,
    and the page would simply never finish.
  * `list_select_related` wherever `list_display` crosses a relation, because a
    changelist is the one place an N+1 stays invisible until the page is opened
    on real data.

Not registered: TSContentArea, TSBlockElement, TSLine, TSImage, LSSegment. They
are machine output, reached from the row above them, and a changelist over
millions of typeset lines is not a tool.

No ImportExportMixin anywhere. The old project wired django-import-export into
nine ModelResource classes that contained no logic at all -- just the stock CSV
buttons -- and that is not how data gets into this system.

This file imports for the side effect: every @admin.register in the modules below
runs when Django loads `vault.admin`. Nothing here is meant to be imported from.
"""

from vault.admin import background  # noqa: F401
from vault.admin import essentials  # noqa: F401
from vault.admin import facets  # noqa: F401
from vault.admin import findings  # noqa: F401
from vault.admin import library  # noqa: F401
from vault.admin import structure  # noqa: F401
