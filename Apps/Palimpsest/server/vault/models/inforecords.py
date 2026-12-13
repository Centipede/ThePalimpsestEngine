"""
Info records: the processing manifests, and the obsolete kinds beside them.

One of these rows hangs off a section, a segment or a content block and carries a
JSON payload whose shape depends on `kind`. Only one kind is read here:

    processing_manifest   what has been generated for this node, and must not be
                          generated again

    emphasis              (content blocks only) coloured fragments the frontend
                          draws over the paragraph. Read, because
                          ContentBlockView.vue draws them.

    summary               superseded by EssentialDigest
    named_entities        superseded by FindingContext / FindingOccurrence
    queries               segment-level, never served

The superseded kinds keep their place in `Kind.choices` because the live table
holds rows with those values and a model that cannot name them cannot read the
table. Nothing serializes them; the section maintenance endpoint deletes them,
which is the only thing left that mentions them by name.

**A manifest's `completed` lists are binary flags.** A name present means the
work is done and must not be redone; a name absent means nothing about it is
trusted, so a re-run discards any leftovers and regenerates. That convention is
the invalidation mechanism the whole gather pipeline turns on, and it is why
clearing a name is how you ask for work to happen again.
"""

import datetime
from typing import Any, Dict, List

from django.db import models
from pydantic import BaseModel, Field

from vault.models import defaults


class PMLogEntry(BaseModel):
    """One attempt at some step, and what went wrong with it."""

    when: datetime.datetime
    notes: Dict[str, Any] = Field(default_factory=dict)
    errors: List[str] = Field(default_factory=list)


class SectionInfoRecord(models.Model):
    class PMCompleted(BaseModel):
        """
        Defaults matter here: a manifest written before one of these fields
        existed, or an empty content_js, must still validate rather than fall
        through to an unvalidated save.
        """

        facets: List[str] = Field(
            default_factory=list,
            description="machine_name_plural: every enabled section_one/few/many "
            "variant ran without error",
        )
        facet_contexts: List[str] = Field(
            default_factory=list,
            description="machine_name_plural: block findings in this section are "
            "clustered into FindingContexts",
        )
        essentials: List[str] = Field(
            default_factory=list, description="'digest' / 'outline' / 'absorbed'"
        )

    class ProcessingManifest(BaseModel):
        completed: "SectionInfoRecord.PMCompleted" = Field(
            default_factory=lambda: SectionInfoRecord.PMCompleted()
        )
        log: List[PMLogEntry] = Field(default_factory=list)

    class Kind(models.TextChoices):
        PROCESSING_MANIFEST = "processing_manifest", "Processing Manifest"
        SUMMARY = "summary", "Summary"
        NAMED_ENTITIES = "named_entities", "Named Entities"

    class Source(models.TextChoices):
        OPENAI_API = "openai", "OpenAI"
        LLAMA_AI1 = "llama", "Llama 3.2"
        SPACY = "spacy", "Spacy"

    of_section = models.ForeignKey(
        "vault.LSSection",
        on_delete=models.SET_NULL,
        null=True,
        related_name="inforecords",
    )
    # The soft coordinate, kept alongside the FK. It is what survives a
    # restructure, and what the eventual federation design promotes to being
    # authoritative -- see FutureArchitectureDossier.md section 2.
    of_section_pf = models.CharField(
        null=True, blank=True, help_text="Section full path"
    )
    in_book_mn = models.CharField(
        max_length=200, null=True, blank=True, help_text="Book machine name"
    )

    kind = models.CharField(
        max_length=50, choices=Kind.choices, default=Kind.PROCESSING_MANIFEST
    )
    source = models.CharField(
        max_length=50, choices=Source.choices, default=Source.OPENAI_API
    )

    created_at = models.DateTimeField(auto_now_add=True)
    created_info = models.TextField(blank=True, null=True)

    content_js = models.JSONField(default=defaults.inforecord_content)

    valid = models.BooleanField(default=True)
    validated_at = models.DateTimeField(blank=True, null=True)
    version_info = models.JSONField(
        default=dict, help_text="Example: { note: 'conversion_from_summary_entities'}"
    )

    scheduled = models.BooleanField(default=False)
    progress = models.JSONField(default=defaults.inforecord_progress)

    class Meta:
        db_table = "testbooks_sectioninforecord"

    def __str__(self):
        return f"{self.kind} of {self.of_section_pf}"


class SegmentInfoRecord(models.Model):
    class PMCompleted(BaseModel):
        facets: List[str] = Field(default_factory=list)
        essentials: List[str] = Field(default_factory=list)

    class ProcessingManifest(BaseModel):
        completed: "SegmentInfoRecord.PMCompleted" = Field(
            default_factory=lambda: SegmentInfoRecord.PMCompleted()
        )
        log: List[PMLogEntry] = Field(default_factory=list)

    class Kind(models.TextChoices):
        PROCESSING_MANIFEST = "processing_manifest", "Processing Manifest"
        SUMMARY = "summary", "Summary"
        QUERIES = "queries", "Queries"

    class Source(models.TextChoices):
        OPENAI_API = "openai", "OpenAI"
        LLAMA_AI1 = "llama", "Llama 3.2"
        SPACY = "spacy", "Spacy"

    of_segment = models.ForeignKey(
        "vault.LSSegment",
        on_delete=models.SET_NULL,
        null=True,
        related_name="inforecords",
    )
    of_segment_pi = models.CharField(
        null=True, blank=True, help_text="Segment path id"
    )
    in_section_pf = models.CharField(
        null=True, blank=True, help_text="Section full path"
    )
    in_book_mn = models.CharField(
        max_length=200, null=True, blank=True, help_text="Book machine name"
    )

    # Note the default: SUMMARY, not PROCESSING_MANIFEST. Production has it that
    # way and it is not ours to tidy while the old Django still writes these.
    kind = models.CharField(max_length=50, choices=Kind.choices, default=Kind.SUMMARY)
    source = models.CharField(
        max_length=50, choices=Source.choices, default=Source.OPENAI_API
    )

    created_at = models.DateTimeField(auto_now_add=True)
    created_info = models.TextField(blank=True, null=True)

    content_js = models.JSONField(default=defaults.inforecord_content)

    valid = models.BooleanField(default=True)
    validated_at = models.DateTimeField(blank=True, null=True)
    version_info = models.JSONField(default=dict)

    scheduled = models.BooleanField(default=False)
    progress = models.JSONField(default=defaults.inforecord_progress)

    class Meta:
        db_table = "testbooks_segmentinforecord"

    def __str__(self):
        return f"{self.kind} of {self.of_segment_pi}"


class ContentInfoRecord(models.Model):
    class PMCompleted(BaseModel):
        facets: List[str] = Field(
            default_factory=list,
            description="machine_name_plural: block-level extraction ran without "
            "error, zero findings included",
        )
        essentials: List[str] = Field(default_factory=list, description="'digest'")

    class ProcessingManifest(BaseModel):
        completed: "ContentInfoRecord.PMCompleted" = Field(
            default_factory=lambda: ContentInfoRecord.PMCompleted()
        )
        log: List[PMLogEntry] = Field(default_factory=list)

    class Kind(models.TextChoices):
        PROCESSING_MANIFEST = "processing_manifest", "Processing Manifest"
        SUMMARY = "summary", "Summary"
        NAMED_ENTITIES = "named_entities", "Named Entities"
        EMPHASIS = "emphasis", "Emphasis"

    class Source(models.TextChoices):
        OPENAI_API = "openai", "OpenAI"
        LLAMA_AI1 = "llama", "Llama 3.2"
        SPACY = "spacy", "Spacy"

    of_content = models.ForeignKey(
        "vault.LSContent",
        on_delete=models.SET_NULL,
        null=True,
        related_name="inforecords",
    )
    of_content_pi = models.CharField(
        null=True, blank=True, help_text="Content block path id"
    )
    in_section_pf = models.CharField(
        null=True, blank=True, help_text="Section full path"
    )
    in_book_mn = models.CharField(
        max_length=200, null=True, blank=True, help_text="Book machine name"
    )

    kind = models.CharField(max_length=50, choices=Kind.choices, default=Kind.SUMMARY)
    source = models.CharField(
        max_length=50, choices=Source.choices, default=Source.OPENAI_API
    )

    created_at = models.DateTimeField(auto_now_add=True)
    created_info = models.TextField(blank=True, null=True)

    content_js = models.JSONField(default=defaults.inforecord_content)

    valid = models.BooleanField(default=True)
    validated_at = models.DateTimeField(blank=True, null=True)
    version_info = models.JSONField(default=dict)

    class Meta:
        db_table = "testbooks_contentinforecord"

    def __str__(self):
        return f"{self.kind} of {self.of_content_pi}"
