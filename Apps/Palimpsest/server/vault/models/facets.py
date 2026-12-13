"""
Facets: the configurable axes of study, and where each one is switched on.

A facet is a question put to the corpus -- people, places, concepts, whatever a
reader decides matters. A facet query holds the per-language prompts and optional
result schemas; an application binds a facet to a book or to a topic and says at
which levels it is used.

The cascade at the bottom of this file is the rule the whole feature rests on:
**a book-level application wins, otherwise the first topic-level one.** Three
functions implement it, for three call shapes, and they must agree.
"""

from django.db import models


class FacetQuery(models.Model):
    """One axis of study, with its prompts and schemas."""

    class ProvidedQueryData(models.TextChoices):
        FULL_TEXT = "full_text", "Full Text"
        SUMMARY = "summary", "Summary"
        FINDINGS = "findings", "Findings"

    name = models.CharField(max_length=500)
    order_key = models.IntegerField(default=0)

    # The API refers to facets by machine name rather than by id, which is what
    # will let two libraries name the same concept differently without the study
    # side having to care -- see FutureArchitectureDossier.md section 1.3.
    machine_name_singular = models.CharField(max_length=500, unique=True)
    machine_name_plural = models.CharField(max_length=500, unique=True)
    symbol = models.CharField(
        max_length=50, help_text="Symbol for this query. Unicode or icon name"
    )
    prose_description = models.TextField(
        null=True,
        blank=True,
        help_text="The user's own description in plain words. What is the concept about.",
    )

    query_block = models.JSONField(
        null=True,
        blank=True,
        help_text="Per language: the prompt used to locate findings in one block.",
    )
    query_section_one = models.JSONField(
        null=True,
        blank=True,
        help_text="Per language: the prompt used to find a section's dominant finding.",
    )
    query_section_few = models.JSONField(
        null=True,
        blank=True,
        help_text="Per language: the prompt used to find a few central findings.",
    )
    query_section_many = models.JSONField(
        null=True,
        blank=True,
        help_text="Per language: the prompt used to find many tag-like findings.",
    )

    query_data = models.CharField(
        max_length=20,
        choices=ProvidedQueryData.choices,
        default=ProvidedQueryData.FULL_TEXT,
    )

    schema_scratchpad = models.TextField(
        null=True,
        blank=True,
        help_text="Paste Pydantic code here for reference or development.",
    )
    schema_section_one = models.JSONField(
        null=True,
        blank=True,
        help_text="Optional result shape for one central finding. If set, the "
        "occurrence stores its data in extracted_data.",
    )
    schema_section_few = models.JSONField(
        null=True, blank=True, help_text="Optional result shape for a few findings."
    )
    schema_section_many = models.JSONField(
        null=True, blank=True, help_text="Optional result shape for many findings."
    )

    class Meta:
        db_table = "testbooks_facetquery"

    def __str__(self):
        return self.machine_name_singular


class FacetApplication(models.Model):
    """
    A facet switched on for a book, or suggested for a topic.

    One application covers every use of the facet in the book's sections,
    segments and blocks. There should be one per book, kept separate from topic
    applications -- the cascade below depends on that separation.
    """

    facet = models.ForeignKey(
        FacetQuery,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="facetapplications",
    )
    book = models.ForeignKey(
        "vault.Book",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="facetapplications",
    )
    topic = models.ForeignKey(
        "vault.Topic",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="facetapplications",
    )

    disable = models.BooleanField(default=False)

    use_section_one = models.BooleanField(
        default=False, help_text="Locate a central or dominant finding in sections?"
    )
    use_section_few = models.BooleanField(
        default=False, help_text="Locate a few central findings in sections?"
    )
    use_section_many = models.BooleanField(
        default=False, help_text="Locate many tag-like findings in sections?"
    )

    use_segment_one = models.BooleanField(
        default=False, help_text="Locate a central or dominant finding in segments?"
    )
    use_segment_few = models.BooleanField(
        default=False, help_text="Locate a few central findings in segments?"
    )
    use_segment_many = models.BooleanField(
        default=False, help_text="Locate many tag-like findings in segments?"
    )

    use_content_all = models.BooleanField(
        default=False, help_text="Locate all findings in content blocks?"
    )

    render_method = models.JSONField(
        null=True,
        blank=True,
        help_text="Pydantic model: {'method': 'time_period' | 'geographical_area'}",
    )

    class Meta:
        db_table = "testbooks_facetapplication"

    def __str__(self):
        return f"Of facet {self.facet.machine_name_singular if self.facet_id else '?'}"


def cascade_facets_for_book(book, facet):
    """
    The application that governs one (book, facet) pair, or None.

    The book's own application wins. Failing that, the first application found on
    any of the book's topics. One query per level, so this is the single-pair
    version -- a response rendering many books uses the bulk pair below.
    """
    application = FacetApplication.objects.filter(book=book, facet=facet).first()
    if application:
        return application

    for topic in book.topics.all():
        application = FacetApplication.objects.filter(topic=topic, facet=facet).first()
        if application:
            return application

    return None


def load_topic_facet_applications():
    """
    Every topic-level application as {(topic_id, facet_id): application}, so a
    caller resolving the cascade for many books does it without a query per book
    and facet.
    """
    applications = {}
    for application in FacetApplication.objects.filter(topic__isnull=False):
        # setdefault mirrors the .first() above: the earliest row wins.
        applications.setdefault((application.topic_id, application.facet_id), application)
    return applications


def cascade_facets_for_book_bulk(book, facets, topic_applications):
    """
    The same cascade, resolved in Python from data the caller already holds.

    The book's own level is read through the `facetapplications` and `topics`
    accessors, so prefetching those two makes this cost no queries at all --
    which is the whole point, and why BookSerializer caches both inputs on the
    serializer context rather than loading them per book.

    Returns the applications that are not disabled, in facet order.
    """
    book_level = {}
    for application in book.facetapplications.all():
        # The reverse accessor holds exactly the applications for this book.
        book_level.setdefault(application.facet_id, application)

    resolved = []
    for facet in facets:
        application = book_level.get(facet.id)
        if application is None:
            for topic in book.topics.all():
                application = topic_applications.get((topic.id, facet.id))
                if application is not None:
                    break
        if application and not application.disable:
            resolved.append(application)
    return resolved


def get_active_facets_for_book(book):
    """
    Every facet whose cascaded application is not disabled, in facet order.

    One query per facet per level, so this is for a single book. The bulk pair
    above is what a list of books uses.
    """
    active = []
    for facet in FacetQuery.objects.all():
        application = cascade_facets_for_book(book, facet)
        if application and not application.disable:
            active.append(facet)
    return active
