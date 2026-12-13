"""
Findings: what a facet located, grouped, and sometimes identified.

The three-level shape is the point and is worth stating once:

    FindingOccurrence   one mention, in one place, with its quote
    FindingContext      the occurrences that are the same thing, within one
                        section -- the unit the frontend draws as a chip
    FoundIdentity       the real-world thing those contexts refer to, with a
                        Wikidata QID

A context may have no identity, and most do not. An identity may gather contexts
from many books, which is the whole value: the same person met in three
different works. `FindingCandidate` is the proposal in between -- this identity
might be that context -- and it is what the candidate work area reviews.
"""

from django.conf import settings
from django.db import models


class FoundIdentity(models.Model):
    """
    A real-world thing, identified: a person, a place, a work, a concept.

    The dossier fields are expensive to produce and large to transfer, which is
    why the list view defers them and only `?include_dossier=1` loads them.
    """

    of_facet = models.ForeignKey(
        "vault.FacetQuery",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="foundidentities",
    )

    name = models.CharField(max_length=200, help_text="Wikidata: Title")
    wikidata_qid = models.CharField(max_length=500)
    wikipedia_url = models.URLField(null=True, blank=True)
    wikimedia_url = models.URLField(null=True, blank=True)
    properties = models.JSONField(default=dict, null=True, blank=True)

    llm_wikipedia = models.TextField(
        null=True, blank=True, help_text="LLM dense summary of the Wikipedia article"
    )
    llm_corpus = models.TextField(
        null=True,
        blank=True,
        help_text="LLM dense summary of the occurrences linked so far",
    )
    dossier_built_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When llm_wikipedia / llm_corpus were last generated.",
    )
    dossier_info = models.JSONField(
        default=dict,
        blank=True,
        help_text="Example: {'wikipedia_title': '...', 'corpus_occurrence_count': 23}",
    )

    class Meta:
        db_table = "testbooks_foundidentity"

    def __str__(self):
        return f"{self.name} ({self.wikidata_qid})"

    def dossier_text(self):
        """
        The two dossier halves as one block, or None if neither exists.

        What a comparison pass reads. Returns None rather than an empty string so
        a caller can tell "no dossier" from "an empty dossier".
        """
        parts = [p for p in (self.llm_wikipedia, self.llm_corpus) if p]
        return "\n\n".join(parts) if parts else None

    def linked_occurrences(self):
        """Every occurrence reached through this identity's contexts."""
        return FindingOccurrence.objects.filter(of_context__of_identity=self)


class FindingContext(models.Model):
    """
    One thing a facet found, within one section: a chip in the reader.

    A context is section-scoped by design. The same person appearing in chapter 2
    and chapter 9 is two contexts, joined -- if anyone joins them -- by a shared
    `of_identity`. That keeps a section's findings readable without loading the
    book.

    `name_probably` is the name built by looking at every occurrence, since the
    text rarely spells it the same way twice.
    """

    in_book_mn = models.CharField(
        max_length=200, null=True, blank=True, help_text="Book machine name"
    )
    in_section = models.ForeignKey(
        "vault.LSSection",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="findingcontexts",
    )
    in_section_pf = models.CharField(
        null=True, blank=True, help_text="Section full path"
    )

    of_facet = models.ForeignKey(
        "vault.FacetQuery",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="findingcontexts",
    )
    of_identity = models.ForeignKey(
        FoundIdentity,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="findingcontexts",
        help_text="If set, this is known finding",
    )

    name_probably = models.CharField(
        max_length=500,
        null=True,
        blank=True,
        help_text="The name as constructed by looking at all occurrences",
    )

    owned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="my_findingcontexts",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    modified_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "testbooks_findingcontext"

    def __str__(self):
        return self.name_probably or f"context {self.pk}"


class FindingOccurrence(models.Model):
    """
    One mention of one finding, in one place, with the words that said so.

    `scope` records which level produced it, because the same facet is asked at
    three different sizes and an occurrence found by reading a whole section is
    not the same kind of evidence as one found in a single paragraph. The
    coordinate fields are filled to match: a content-scope occurrence has
    `in_block`, a section-scope one does not.
    """

    class Scope(models.TextChoices):
        SECTION = "section", "Section Level"
        SEGMENT = "segment", "Segment Level"
        CONTENT = "content", "Content Level"

    of_context = models.ForeignKey(
        FindingContext,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="occurrences",
    )
    of_facet = models.ForeignKey(
        "vault.FacetQuery",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="findingoccurrences",
    )

    scope = models.CharField(
        max_length=20, choices=Scope.choices, default=Scope.SECTION
    )

    in_book = models.ForeignKey(
        "vault.Book",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="findingoccurrences",
    )
    in_book_mn = models.CharField(
        max_length=200, null=True, blank=True, help_text="Book machine name"
    )
    in_section = models.ForeignKey(
        "vault.LSSection",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="findingoccurrences",
    )
    in_section_pf = models.CharField(
        null=True, blank=True, help_text="Section full path"
    )
    in_block = models.ForeignKey(
        "vault.LSContent",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="findingoccurrences",
    )
    in_block_pi = models.CharField(
        null=True, blank=True, help_text="Content block path id"
    )
    on_page = models.ForeignKey(
        "vault.Page",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="findingoccurrences",
    )

    name = models.CharField(
        max_length=500, null=True, blank=True, help_text="Name used in local context"
    )
    description = models.TextField(
        null=True, blank=True, help_text="Explain the use in the context"
    )
    quote = models.TextField(
        null=True, blank=True, help_text="Exact words in local context"
    )

    extracted_data = models.JSONField(
        default=dict,
        null=True,
        blank=True,
        help_text="Data extracted using the provided schema",
    )
    subquery_tag = models.CharField(
        max_length=200,
        null=True,
        blank=True,
        help_text="A single FacetQuery spans several possible sub queries: "
        "one/few/many of various types. This field is for determining that type.",
    )

    owned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="my_findingoccurrences",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    modified_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "testbooks_findingoccurrence"

    def __str__(self):
        return self.name or f"occurrence {self.pk}"


class FindingCandidate(models.Model):
    """
    A proposal: this identity might be that context.

    Two stages, cheap then careful. Triage asks "is this worth a close look?"
    over many pairs; the compare pass reads properly and sets `probability` and
    `reasoning`. The ordering below puts the most probable first and the
    not-yet-scored last, which is what the work area wants without sorting in
    Python.

    `dismissed` is a third verdict beside accepted and rejected, and it is not a
    weaker rejection: it means the question should not have been asked, usually
    because the context already carries a rival identity.
    """

    class Stage(models.TextChoices):
        TRIAGE = "triage", "Triage (cheap, wide)"
        COMPARED = "compared", "Compared (close reading)"

    class Verdict(models.TextChoices):
        PENDING = "pending", "Awaiting review"
        ACCEPTED = "accepted", "Accepted"
        REJECTED = "rejected", "Rejected"
        DISMISSED = "dismissed", "Dismissed (no action)"

    of_identity = models.ForeignKey(
        FoundIdentity,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="findingcandidates",
        help_text="Link this solid identity to a suggested context.",
    )
    of_context = models.ForeignKey(
        FindingContext,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="candidates",
        help_text="The unidentified context being proposed. CASCADE: a candidate "
        "for a deleted context means nothing, and contexts are deleted routinely "
        "by cleanup_empty_contexts.",
    )
    of_facet = models.ForeignKey(
        "vault.FacetQuery",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="findingcandidates",
    )

    in_book_mn = models.CharField(
        max_length=200, null=True, blank=True, help_text="Book machine name"
    )
    in_section_pf = models.CharField(
        null=True, blank=True, help_text="Section full path"
    )

    stage = models.CharField(max_length=20, choices=Stage.choices, default=Stage.TRIAGE)
    verdict = models.CharField(
        max_length=20, choices=Verdict.choices, default=Verdict.PENDING
    )

    triage_probability = models.FloatField(
        null=True,
        blank=True,
        help_text="0-1 from the wide triage pass: is this even worth a close look?",
    )
    probability = models.FloatField(
        null=True,
        blank=True,
        help_text="0-1 from the close comparison. Null until the compare pass has run.",
    )
    reasoning = models.TextField(
        null=True,
        blank=True,
        help_text="Why the model thinks these are the same. Shown to the user.",
    )
    evidence = models.JSONField(
        default=dict,
        blank=True,
        help_text="Example: {'decisive_quotes': [...], 'model': 'gpt-6-luna'}",
    )

    suggested_at = models.DateTimeField(auto_now_add=True)
    suggested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="my_findingcandidates",
        help_text="The user who suggested this connection. Null if this is a "
        "system suggestion.",
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="my_decided_findingcandidates",
        help_text="The user who accepted or rejected. Null if the system rejected "
        "it on a low score.",
    )

    class Meta:
        db_table = "testbooks_findingcandidate"
        # Both expressions are on this table's own columns, so no join is paid
        # for. nulls_last is what keeps un-compared candidates out of the way.
        ordering = [
            models.F("probability").desc(nulls_last=True),
            models.F("triage_probability").desc(nulls_last=True),
            "id",
        ]
        constraints = [
            models.UniqueConstraint(
                fields=("of_identity", "of_context"),
                name="uniq_candidate_identity_context",
            )
        ]

    def __str__(self):
        return f"candidate {self.pk}: {self.verdict}"


def derive_finding_scope(in_block=None, in_section=None):
    """
    The scope a finding's own pointers imply -- one definition, every writer.

    The column needs a default, and no single default is correct: 'section'
    mislabels a block finding and 'content' mislabels a section finding. So every
    creation site states the scope, and this is the only place that decides what
    it should be. Two call sites used to decide it separately, and a disagreement
    here shows up as findings the reader silently filters out.

    Only the **presence** of each pointer is inspected, never its value, so a
    caller doing a bulk update can ask what the rule says by passing any
    non-None stand-in.

    There is no segment branch, even though `Scope.SEGMENT` exists: nothing
    writes a segment-level finding yet. The choice is in the model because
    production's column has it, not because anything here can produce one.
    """
    if in_block is not None:
        return FindingOccurrence.Scope.CONTENT
    if in_section is not None:
        return FindingOccurrence.Scope.SECTION
    # No pointers at all: nothing better to say, and the column has always
    # meant this.
    return FindingOccurrence.Scope.SECTION
