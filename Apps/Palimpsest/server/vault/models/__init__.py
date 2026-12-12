"""
The library's models, and the one rule that governs all of them.

**The table names are the old app's.** Every model here sets `db_table` to
`testbooks_*`. That is deliberate and is the hinge the whole migration turns on:
the same code serves a fresh empty database and the OLD PRODUCTION database,
which the old Django still owns. Clean Python names, legacy table names. The
rename to `vault_*` is one `AlterModelTable` per model, written only once the old
Django is switched off for good -- see Documentation/Planning/BackendMigration.md
section 2.

Two consequences worth knowing before editing anything in this package:

  * **Each model is a column SUBSET of its production table**, never a superset.
    Everything omitted is nullable there, so reads, updates and inserts all work
    against the live tables. `Page` is the one exception and says so in its own
    docstring. Do not add a column production does not have without working out
    what that does to shared mode.

  * **The field definitions were derived from the old app's migration end state,
    not from its models.py.** That source file has drifted from its own database
    before, so the database is the authority. `manage.py vault_schema_check`
    re-checks the agreement at any time, and is the thing to run after touching a
    field here.

The package is split by subject only. `from vault.models import Book` works
exactly as it did when this was a single module; this file is the only place that
lists everything.
"""

from vault.models.library import Author, Book, Topic

__all__ = [
    "Author",
    "Book",
    "Topic",
]
