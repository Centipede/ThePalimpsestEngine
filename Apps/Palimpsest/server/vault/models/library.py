"""
Topics, authors and books -- the catalogue the book list is built from.

The package docstring carries the rule about `db_table` and about these models
being column subsets of their production tables. Read it first.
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

    Also omitted: `link_sr_workspace`, an FK into the retired `testscanningroom`
    app. All four columns are nullable in production, so leaving them out costs
    nothing -- reads, updates and inserts against the live table all still work.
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

    def pages_ordered(self):
        return self.pages.order_by("page_number")

    def page_ranges(self):
        """
        The book's pages as '1-240', or '1-12, 15-240' where a scan is missing.

        One query, and the fallback rather than the usual path: a list view
        hands the numbers over pre-aggregated through `agg_page_numbers`,
        because this method called once per book is one scan per row. The
        serializer prefers the annotation and lands here only on a detail view,
        where there is exactly one book.
        """
        from vault.tools.paths import format_numbers_as_ranges

        return format_numbers_as_ranges(
            self.pages_ordered().values_list("page_number", flat=True)
        )

    def get_thumbnail_url(self):
        """
        The cover, from the uploaded file if there is one and the remote URL
        otherwise, or None.

        The uploaded file wins because it is the one this system controls; the
        remote URL is a borrowed address that can go away.
        """
        if self.thumbnail_local:
            return self.thumbnail_local.url
        if self.thumbnail_url:
            return self.thumbnail_url
        return None

    def __str__(self):
        return self.title
