"""
Search blocks: the corpus, chunked for retrieval.

A search block is a span of a section's content, sized for a query rather than
for reading: `num_tokens` tokens of text, the content blocks it was cut from, and
two representations of it -- a Postgres full-text vector and a 768-dimension
embedding.

Only the full-text half is used here. `/search/corpus/` runs Postgres FTS, which
needs nothing but Postgres; the embedding column is read by the semantic
operators, which need a model this backend does not load, so those operators
raise rather than pretend.
"""

from django.contrib.postgres.fields import ArrayField
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVectorField
from django.db import models
from pgvector.django import HnswIndex, VectorField


class SearchBlock(models.Model):
    """
    One retrievable span, derived from a section, a content record or a section
    record.

    **One production column is deliberately absent: `of_qa`**, an FK into
    `teststudy.QuestionAnswer`, which does not exist in this backend. It is
    nullable, so reads and writes are safe -- but a search block derived from a
    study question is invisible here, which makes corpus search over study
    objects quietly incomplete rather than broken. That is recorded in
    `vault/compat.py` as well as here, because a silently partial answer is worth
    two mentions.
    """

    of_section = models.ForeignKey(
        "vault.LSSection",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="searchblocks",
    )
    of_section_info = models.ForeignKey(
        "vault.SectionInfoRecord",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="searchblocks",
    )
    of_content_info = models.ForeignKey(
        "vault.ContentInfoRecord",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="searchblocks",
    )

    # The span's bounds, plus every content id inside it. The array is
    # denormalised on purpose: it is what lets a hit be traced back to
    # paragraphs without walking the order keys again.
    first_included = models.ForeignKey(
        "vault.LSContent",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="searchblocks_first",
    )
    last_included = models.ForeignKey(
        "vault.LSContent",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="searchblocks_last",
    )
    used_contents = ArrayField(models.BigIntegerField(), null=True, blank=True)

    order_key = models.IntegerField(default=0)
    num_tokens = models.IntegerField(default=0)
    text = models.TextField(null=True, blank=True)
    language = models.CharField(
        max_length=10,
        default="en",
        help_text="The language of the content. Always take from the source book.",
    )

    search_pg_fts = SearchVectorField(
        null=True, blank=True, help_text="Postgresql Full Text Search"
    )
    search_mpnet_v2 = VectorField(
        dimensions=768,
        null=True,
        blank=True,
        help_text="Vector embeddings (all-mpnet-base-v2) of the content",
    )

    class Meta:
        db_table = "testbooks_searchblock"
        indexes = [
            # Both named with production's names. The HNSW index was always
            # explicitly named; the GIN one Django named itself, and spelling it
            # out here means a phase-C restore brings exactly the index this app
            # expects. See the note on LSContent's index.
            HnswIndex(
                name="search_mpnet_v2_index",
                fields=["search_mpnet_v2"],
                m=16,
                ef_construction=64,
                opclasses=["vector_cosine_ops"],
            ),
            GinIndex(fields=["search_pg_fts"], name="testbooks_s_search__f82d02_gin"),
        ]

    def __str__(self):
        return f"searchblock {self.pk} ({self.num_tokens} tokens)"
