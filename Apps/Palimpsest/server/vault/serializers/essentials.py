"""
The digest and the outline: what a section or a block was found to be about.

Read-only and small. Depends on nothing but the models, so it sits at the bottom
of the serializer import graph and the dependency runs one way only.
"""

from rest_framework import serializers

from vault.models import EssentialApplication, EssentialDigest, EssentialOutline


class EssentialDigestSerializer(serializers.ModelSerializer):
    """
    The five prose fields, plus the one thing a reader of them needs to know:
    whether they describe the section alone or the section and everything beneath
    it. `absorbed_at` is that answer.

    The `own_*` five are deliberately absent. This serializer is nested in the
    structure payloads, where a second copy of every summary would double their
    size for the sake of one maintenance screen -- see the detail serializer,
    which is asked for one section at a time.
    """

    class Meta:
        model = EssentialDigest
        fields = [
            "caption",
            "theme",
            "prose_summary",
            "brief_summary",
            "llm_summary",
            "absorbed_at",
        ]


class EssentialDigestDetailSerializer(EssentialDigestSerializer):
    """The same, plus what the section's own text alone established."""

    class Meta(EssentialDigestSerializer.Meta):
        fields = EssentialDigestSerializer.Meta.fields + [
            "own_caption",
            "own_theme",
            "own_prose_summary",
            "own_brief_summary",
            "own_llm_summary",
        ]


class EssentialOutlineSerializer(serializers.ModelSerializer):
    class Meta:
        model = EssentialOutline
        fields = ["segments"]


class EssentialApplicationSerializer(serializers.ModelSerializer):
    """
    Which essentials a book or a topic is configured to want.

    Not nested anywhere yet -- the admin screen is the only reader -- but the
    field list is the frontend's `EssentialApplication`, so it is ready when one
    arrives.
    """

    class Meta:
        model = EssentialApplication
        fields = [
            "id",
            "book",
            "with_topics",
            "use_section_digest",
            "use_section_outline",
        ]
