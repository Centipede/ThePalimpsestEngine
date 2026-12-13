"""
Findings and identities: what was found, who it turned out to be, and the
proposals still awaiting a verdict.

Imports from `serializers.facets` and nothing else in this package, so the
dependency runs one way only -- `structure` and `library` import from here, never
the reverse.

Two properties in here are load-bearing rather than decorative, and both exist
because a serializer runs once per row:

  * **`candidate_counts` is read, never counted.** The view precomputes the whole
    page's counts with `decisions.pending_candidate_counts` and puts them in the
    context. A `.count()` in that method would be one query per finding group on
    the page.
  * **`path_coded` is read from a map when there is one.** `full_path_coded()`
    walks `ancestors()`, which is an ltree query per section.
"""

from rest_framework import serializers

from vault.compat import ConstantListField
from vault.models import (
    Book,
    FacetQuery,
    FindingCandidate,
    FindingContext,
    FindingOccurrence,
    FoundIdentity,
    LSSection,
)
from vault.serializers.facets import FacetQueryBriefSerializer


# --- navigation targets -----------------------------------------------------


class InBookSerializer(serializers.ModelSerializer):
    """
    The book as a navigation target. Pointedly not `BookSerializer`, which
    renders page ranges, topics and the cascaded facet applications -- none of
    which a link needs.
    """

    class Meta:
        model = Book
        fields = ["id", "machine_name", "abbrev", "title"]


class InSectionSerializer(serializers.ModelSerializer):
    path_coded = serializers.SerializerMethodField()
    title = serializers.CharField(source="title_text")

    class Meta:
        model = LSSection
        fields = ["id", "path_full", "path_coded", "title"]

    def get_path_coded(self, obj):
        # A view rendering many sections hands the page over pre-resolved
        # through paths.coded_path_map(); a single hit falls through to the walk.
        cached = self.context.get("coded_paths")
        if cached is not None and obj.pk in cached:
            return cached[obj.pk]
        return obj.full_path_coded()


# --- occurrences ------------------------------------------------------------


class FindingOccurrenceSerializer(serializers.ModelSerializer):
    of_facet = serializers.CharField(
        source="of_facet.machine_name_singular",
        read_only=True,
        allow_null=True,
        default=None,
    )

    class Meta:
        model = FindingOccurrence
        # `scope` is read-only on purpose: it is derived from the row's own
        # pointers by derive_finding_scope, never chosen by a client. This
        # serializer is read-shaped generally -- it exposes in_block_pi but not
        # the in_block FK -- so creating through it would make a row with no
        # block pointer. curation.create_manual_occurrence is the creation route.
        fields = [
            "id",
            "name",
            "description",
            "quote",
            "extracted_data",
            "scope",
            "in_block_pi",
            "on_page",
            "of_context",
            "of_facet",
        ]
        read_only_fields = ["scope"]


# --- identities -------------------------------------------------------------


class FoundIdentityTinySerializer(serializers.ModelSerializer):
    """Just enough to label a candidate row when the queue is not per-identity."""

    class Meta:
        model = FoundIdentity
        fields = ["id", "name", "of_facet"]


class FoundIdentityBriefSerializer(serializers.ModelSerializer):
    """
    The identity as it appears nested inside a context.

    The two dossier fields are several KB each and are opt-in: `include_dossier`
    in the context adds them, and the identity work area is the only caller that
    asks.
    """

    class Meta:
        model = FoundIdentity
        fields = [
            "id",
            "name",
            "wikidata_qid",
            "wikipedia_url",
            "wikimedia_url",
            "properties",
            "of_facet",
            "dossier_built_at",
        ]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if self.context.get("include_dossier"):
            data["llm_wikipedia"] = instance.llm_wikipedia
            data["llm_corpus"] = instance.llm_corpus
        return data


class FoundIdentityRelatedField(serializers.PrimaryKeyRelatedField):
    """Writes as a FoundIdentity pk or null, reads back as the nested brief."""

    def use_pk_only_optimization(self):
        # The real instance is needed, not a PKOnlyObject, because reading
        # renders the nested object rather than the id.
        return False

    def to_representation(self, value):
        return FoundIdentityBriefSerializer(value).data


class FoundIdentitySerializer(serializers.ModelSerializer):
    """
    The full identity record.

    `articles` is a constant [] -- FindingArticle is deferred, not absent from
    the payload. See vault/compat.py.

    The dossier fields are listed and then removed unless asked for, rather than
    added like the brief does, because the detail view is the one place that
    usually wants them: declaring them keeps them writable.
    """

    articles = ConstantListField()

    class Meta:
        model = FoundIdentity
        fields = [
            "id",
            "of_facet",
            "name",
            "wikidata_qid",
            "wikipedia_url",
            "wikimedia_url",
            "properties",
            "articles",
            "dossier_built_at",
            "llm_wikipedia",
            "llm_corpus",
        ]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not self.context.get("include_dossier"):
            data.pop("llm_wikipedia", None)
            data.pop("llm_corpus", None)
        return data


class FoundIdentityRowSerializer(FoundIdentityBriefSerializer):
    """
    One row of the staff work area's first column.

    The brief plus what the column renders: the facet it is grouped under, the
    chip counts, how far the dossier has got, and how much corpus is behind it.
    Never the dossier text -- the list queryset defers those columns so they do
    not leave Postgres at all.
    """

    facet = FacetQueryBriefSerializer(source="of_facet", read_only=True)
    candidate_counts = serializers.SerializerMethodField()
    # Annotated by the viewset. Declared as real fields rather than method fields
    # over getattr, so a missing annotation fails loudly here instead of quietly
    # reporting zero.
    has_dossier = serializers.BooleanField(read_only=True)
    context_count = serializers.IntegerField(read_only=True)
    book_count = serializers.IntegerField(read_only=True)

    class Meta(FoundIdentityBriefSerializer.Meta):
        fields = FoundIdentityBriefSerializer.Meta.fields + [
            "facet",
            "candidate_counts",
            "has_dossier",
            "context_count",
            "book_count",
        ]

    def get_candidate_counts(self, obj):
        return {
            "basis": "identity",
            "of": obj.pk,
            "compared": obj.pending_compared,
            "triage": obj.pending_triage,
        }


# --- contexts ---------------------------------------------------------------


class FindingContextBriefSerializer(serializers.ModelSerializer):
    """
    The group named, without its occurrences. For a list of candidates, where
    forty fat contexts would be forty sets of quotes nobody has asked to read.
    """

    name = serializers.CharField(source="name_probably", read_only=True)
    of_facet = serializers.CharField(
        source="of_facet.machine_name_singular",
        read_only=True,
        allow_null=True,
        default=None,
    )

    class Meta:
        model = FindingContext
        fields = ["id", "name", "of_facet", "of_identity"]


class FindingContextSerializer(serializers.ModelSerializer):
    of_facet = serializers.CharField(
        source="of_facet.machine_name_singular",
        read_only=True,
        allow_null=True,
        default=None,
    )
    of_identity = FoundIdentityRelatedField(
        queryset=FoundIdentity.objects.all(), allow_null=True, required=False
    )

    class Meta:
        model = FindingContext
        fields = ["id", "name_probably", "of_facet", "of_identity"]


class FindingContextFatSerializer(serializers.ModelSerializer):
    name = serializers.CharField(source="name_probably", read_only=True)
    of_facet = serializers.CharField(
        source="of_facet.machine_name_singular",
        read_only=True,
        allow_null=True,
        default=None,
    )
    of_identity = FoundIdentityBriefSerializer(read_only=True)
    occurrences = FindingOccurrenceSerializer(many=True, read_only=True)
    candidate_counts = serializers.SerializerMethodField()

    class Meta:
        model = FindingContext
        fields = [
            "id",
            "name",
            "of_facet",
            "of_identity",
            "occurrences",
            "candidate_counts",
        ]

    def get_candidate_counts(self, obj):
        """
        The "Leopold I (3/72)" chip, precomputed by the view and read from here.

        This serializer runs once per grouped finding in a chapter, so a query
        in this method is multiplied by the number of groups on the page. null
        means the caller did not ask for the chip -- which is every curation
        response, and costs them nothing.
        """
        return (self.context.get("candidate_counts") or {}).get(obj.pk)


class FindingContextWriteSerializer(serializers.ModelSerializer):
    """
    Creating a context through the API, which the read serializers cannot do:
    their `of_facet` is a read-only machine-name string. Needed so a block-level
    finding that belongs in no existing group can be given a new one.

    The denormalized columns are stamped from the resolved section rather than
    accepted from the caller, so they cannot be set to something the FKs
    disagree with.
    """

    of_facet = serializers.PrimaryKeyRelatedField(queryset=FacetQuery.objects.all())
    in_section = serializers.PrimaryKeyRelatedField(queryset=LSSection.objects.all())
    of_identity = serializers.PrimaryKeyRelatedField(
        queryset=FoundIdentity.objects.all(), allow_null=True, required=False
    )

    class Meta:
        model = FindingContext
        fields = ["id", "name_probably", "of_facet", "in_section", "of_identity"]

    def create(self, validated_data):
        section = validated_data["in_section"]
        validated_data["in_section_pf"] = section.path_full
        validated_data["in_book_mn"] = section.of_book.machine_name
        request = self.context.get("request")
        if request is not None and request.user.is_authenticated:
            validated_data["owned_by"] = request.user
        return super().create(validated_data)


# --- candidates -------------------------------------------------------------


class FindingCandidateSerializer(serializers.ModelSerializer):
    """
    A proposal that one unidentified group is this identity. The context comes
    nested, with its occurrences, because the reader decides by reading the
    quotes next to the reasoning.
    """

    of_facet = serializers.CharField(
        source="of_facet.machine_name_singular",
        read_only=True,
        allow_null=True,
        default=None,
    )
    of_identity = FoundIdentityBriefSerializer(read_only=True)
    of_context = FindingContextFatSerializer(read_only=True)

    class Meta:
        model = FindingCandidate
        fields = [
            "id",
            "of_identity",
            "of_context",
            "of_facet",
            "in_book_mn",
            "in_section_pf",
            "stage",
            "triage_probability",
            "probability",
            "verdict",
            "reasoning",
            "evidence",
            "suggested_at",
            "decided_by",
            "decided_at",
        ]
        read_only_fields = fields


class FindingCandidateBriefSerializer(serializers.ModelSerializer):
    """
    One row of the work area's second column: enough to choose which proposal to
    read, and enough to open the chapter in a new tab. The reasoning in full,
    the evidence and the quotes are the detail endpoint's job.

    `in_book_mn` / `in_section_pf` stay as the denormalized strings the model
    carries -- the new-tab URL is built from them -- while `in_book` /
    `in_section` add what the model cannot: the section's title and coded path,
    and the book's title.
    """

    of_facet = serializers.CharField(
        source="of_facet.machine_name_singular",
        read_only=True,
        allow_null=True,
        default=None,
    )
    of_identity = FoundIdentityTinySerializer(read_only=True)
    of_context = FindingContextBriefSerializer(read_only=True)
    in_section = InSectionSerializer(
        source="of_context.in_section", read_only=True, allow_null=True, default=None
    )
    in_book = InBookSerializer(
        source="of_context.in_section.of_book",
        read_only=True,
        allow_null=True,
        default=None,
    )
    # Both annotated by the viewset: a count per row and a Left() of the
    # reasoning, so neither the occurrences nor the full text have to be loaded
    # to render the list.
    occurrence_count = serializers.IntegerField(read_only=True)
    reasoning_preview = serializers.CharField(read_only=True, allow_null=True)

    class Meta:
        model = FindingCandidate
        fields = [
            "id",
            "of_identity",
            "of_context",
            "of_facet",
            "in_book_mn",
            "in_section_pf",
            "in_book",
            "in_section",
            "occurrence_count",
            "stage",
            "triage_probability",
            "probability",
            "verdict",
            "reasoning_preview",
            "suggested_at",
            "decided_at",
        ]
        read_only_fields = fields
