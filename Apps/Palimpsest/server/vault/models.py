"""
The library: topics, authors, books.

Two things about this module are deliberate and should not be "cleaned up".

**The table names are the old app's.** Every model sets db_table to
`testbooks_*`. That is what lets this same code serve a fresh empty database and
the OLD PRODUCTION database, which is the transitional phase the migration is
built around -- clean Python names, legacy table names. The rename to `vault_*`
is a single AlterModelTable migration per model, written only once the old Django
is switched off for good. See Documentation/Planning/BackendMigration.md section 2.

**This is a strict column subset of the production tables.** Everything omitted
(`by_author1_id`, `by_author2_id`, `by_author3_id`, `link_sr_workspace_id`) is
nullable there, so reads, updates and inserts all work against the live tables.
Do not add a column here that production does not have without checking what
that does to shared mode.
"""

from django.contrib.postgres.fields import ArrayField
from django.db import models
from django_ltree.models import TreeModel


class Topic(TreeModel):
    """
    A library category.

    TreeModel supplies `path`, an ltree column, plus parent()/children()/
    ancestors() derived from it -- there is no parent foreign key. The frontend
    receives `path` as a dotted string, because PathValue stringifies that way.
    """

    library_code = models.CharField(max_length=500, null=True, blank=True)
    name = models.CharField(max_length=500)
    prose_description = models.TextField(null=True, blank=True)

    class Meta:
        db_table = "testbooks_topic"
        ordering = ("path",)

    def __str__(self):
        return self.name


class Author(models.Model):
    full_name = models.CharField(max_length=500)
    abbrev = models.CharField(max_length=20, unique=True)

    class Meta:
        db_table = "testbooks_author"

    def __str__(self):
        return self.full_name


class Book(models.Model):
    """
    A publication in the library.

    Note what is NOT here: the old `by_author1/2/3` positional triplet. The
    many-to-many `by_authors` is the real relation, the frontend already prefers
    it via bookAuthorIds(), and not carrying the triplet forward is the point of
    a rewrite rather than a copy.
    """

    title = models.CharField(max_length=500)
    abbrev = models.CharField(max_length=20, unique=True)

    topics = models.ManyToManyField(
        Topic,
        related_name="books",
        blank=True,
        db_table="testbooks_book_topics",
    )

    # The primary author, read directly by the library store's booksByAuthor
    # getter, so it stays a single field rather than folding into by_authors.
    by_author = models.ForeignKey(
        Author,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="books",
    )
    by_authors = models.ManyToManyField(
        Author,
        related_name="books_authored",
        blank=True,
        db_table="testbooks_book_by_authors",
        help_text="Full author set; by_author remains the primary author.",
    )

    language = models.CharField(max_length=10)
    thumbnail_url = models.URLField(null=True, blank=True)
    # Plain ImageField: production uses django-resized's ResizedImageField, but
    # the column is the same varchar and nothing downstream cares how the file
    # was produced, so that dependency is not carried over.
    thumbnail_local = models.ImageField(
        upload_to="books/thumbnails", null=True, blank=True
    )
    # The API lookup key -- BookViewSet routes on this, never on pk.
    machine_name = models.CharField(max_length=200, unique=True)

    # Free-text metadata, distinct from the Author table above.
    authors = ArrayField(models.CharField(max_length=200), default=list, blank=True)
    organizations = ArrayField(models.CharField(max_length=200), default=list, blank=True)
    published = models.DateField(null=True, blank=True)
    physical_properties = models.JSONField(default=dict)

    class Meta:
        db_table = "testbooks_book"
        # No ordering here on purpose. The old Book.Meta ordered by
        # by_author__abbrev, which forces a join on every single query of the
        # model and surprises .values_list().distinct(). The ordering the API
        # promises lives on BookViewSet.queryset, where it is visible.

    def __str__(self):
        return self.title
