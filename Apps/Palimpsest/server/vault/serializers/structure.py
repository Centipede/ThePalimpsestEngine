"""
The logical structure: flows, sections, segments and content blocks.

Four serializers for sections, and the difference between them is what a given
screen is willing to pay for:

  * `LSSectionTreeSerializer` -- the table of contents. Recurses to a requested
    depth, and does it over a map the view built with one query rather than one
    `children()` call per node.
  * `LSSectionSerializer` -- a section as a list entry or an ancestor.
  * `LSSectionFatSerializer` -- the section being read, with its findings and
    essentials.
  * `InSectionSerializer` (in `serializers.findings`) -- a section as a link.

Every optional part is gated on a context flag and returns `None` when it was
not asked for, never an empty object. The frontend's types say `?` for exactly
these keys, and the distinction matters: `null` means "not requested" and `{}`
means "requested and there is nothing", which render differently.
"""

from rest_framework import serializers

from vault.studyrefs import study_references
from vault.models import ContentInfoRecord, LSContent, LSFlow, LSSection, LSSegment
from vault.models import FindingOccurrence
from vault.serializers.essentials import (
    EssentialDigestSerializer,
    EssentialOutlineSerializer,
)
from vault.serializers.findings import (
    FindingContextFatSerializer,
    FindingOccurrenceSerializer,
)


def _path_coded(instance, context):
    """
    A section's coded path, from the page's map when there is one.

    `full_path_coded()` walks `ancestors()`, which is **one ltree query per
    section**. A view rendering a whole table of contents hands the page over
    pre-resolved through `paths.coded_path_map`; the direct walk is the
    single-section fallback.
    """
    cached = context.get("coded_paths")
    if cached is not None and instance.pk in cached:
        return cached[instance.pk]
    return instance.full_path_coded()


def _pageinfo(first_page, last_page, first_content, last_content):
    """
    The `PageInfo` shape, in one place because four serializers emit it.

    `page_name` is a string even though the column is an integer. That is the
    contract the frontend types, and it is the seam that lets page *names*
    ('xii', '12a') replace page numbers after the migration without the frontend
    changing -- see FutureArchitectureDossier.md.
    """
    return {
        "first_page": (
            {"id": first_page.id, "page_name": str(first_page.page_number)}
            if first_page
            else None
        ),
        "first_content": {"id": first_content.id} if first_content else None,
        "last_page": (
            {"id": last_page.id, "page_name": str(last_page.page_number)}
            if last_page
            else None
        ),
        "last_content": {"id": last_content.id} if last_content else None,
    }


# --- content blocks ---------------------------------------------------------


class LSContentSerializer(serializers.ModelSerializer):
    class Meta:
        model = LSContent
        fields = ["path_id", "content_type", "content_text", "content_json"]


class LSContentFatSerializer(serializers.ModelSerializer):
    info = serializers.SerializerMethodField()
    pageinfo = serializers.SerializerMethodField()
    essentials = serializers.SerializerMethodField()
    findings = serializers.SerializerMethodField()

    class Meta:
        model = LSContent
        fields = [
            "path_id",
            "content_type",
            "content_text",
            "content_json",
            "info",
            "pageinfo",
            "essentials",
            "findings",
        ]

    def get_info(self, obj):
        """
        Two kinds of content info record, and both are really read.

        The processing manifest is the maintenance screens'. **The emphases are
        the reader's**: ContentBlockView renders them as highlights over the
        paragraph, which is why EMPHASIS is serialized here even though the
        migration plan expected the info records to serve manifests only.
        `summary` and `named_entities` stay unserialized, as intended -- the
        essentials replaced them.

        `.all()` so a prefetch on `inforecords` is used when the view set one up.
        """
        cont_info = self.context.get("cont_info", [])
        want_manifest = "manifest" in cont_info or "pm" in cont_info
        want_emphasis = "emphasis" in cont_info

        info = {}
        if not (want_manifest or want_emphasis):
            return info

        if want_emphasis:
            info["emphases"] = []

        for record in obj.inforecords.all():
            if (
                want_manifest
                and record.kind == ContentInfoRecord.Kind.PROCESSING_MANIFEST
                and "processing_manifest" not in info
            ):
                info["processing_manifest"] = record.content_js

            if want_emphasis and record.kind == ContentInfoRecord.Kind.EMPHASIS:
                emphasis = record.content_js or {}
                # Both keys or neither: a half-written emphasis would highlight
                # a fragment with no colour, or colour nothing.
                if "color" in emphasis and "fragment" in emphasis:
                    info["emphases"].append(
                        {
                            "color": emphasis["color"],
                            "fragment": emphasis["fragment"],
                        }
                    )

        return info

    def get_pageinfo(self, obj):
        if not self.context.get("pageinfo"):
            return None
        # A block begins and ends on its own page, and is its own first and last
        # content -- which is why both content ids are the block's.
        return _pageinfo(obj.first_page(), obj.last_page(), obj, obj)

    def get_essentials(self, obj):
        """
        A block's own digest and outline.

        `.all()` and then `[0]`, **not `.first()`**: `first()` adds a slice,
        which makes Django ignore a prefetch cache and go back to the database.
        Inside a serializer that runs once per paragraph, that is two queries
        per block -- and the view prefetches both relations precisely so that it
        is none.
        """
        if "essentials" not in self.context.get("cont_info", []):
            return None

        digests = list(obj.essentialdigests.all())
        outlines = list(obj.essentialoutlines.all())
        return {
            "digest": (
                EssentialDigestSerializer(digests[0]).data if digests else None
            ),
            "outline": (
                EssentialOutlineSerializer(outlines[0]).data if outlines else None
            ),
        }

    def get_findings(self, obj):
        if "findings" not in self.context.get("cont_info", []):
            return None
        return {
            "occurrences": FindingOccurrenceSerializer(
                obj.findingoccurrences.all(), many=True, context=self.context
            ).data
        }


# --- segments ---------------------------------------------------------------


class LSSegmentSerializer(serializers.ModelSerializer):
    """
    The segment without its records or its children. Nothing calls it yet --
    every view so far wants the fat form -- but it is the flat listing's shape.
    """

    path = serializers.CharField()

    class Meta:
        model = LSSegment
        fields = [
            "id",
            "path",
            "order_key",
            "path_id",
            "in_section",
            "coverage_spec",
            "is_root",
            "is_leaf",
            "is_fractional",
            "is_contiguous",
        ]


class LSSegmentFatSerializer(serializers.ModelSerializer):
    # PathField subclasses TextField, so declared explicitly: the frontend types
    # Segment.path as a string and PathValue stringifies dotted.
    path = serializers.CharField()
    info = serializers.SerializerMethodField()
    subsegments = serializers.SerializerMethodField()

    class Meta:
        model = LSSegment
        fields = [
            "id",
            "path",
            "order_key",
            "path_id",
            "in_section",
            "coverage_spec",
            "is_root",
            "is_leaf",
            "is_fractional",
            "is_contiguous",
            "info",
            "subsegments",
        ]

    def get_info(self, obj):
        """
        Only the processing manifest.

        The old serializer also offered `sum` and `queries`, reading the SUMMARY
        and QUERIES records through accessors that are deliberately not migrated:
        the essentials replaced segment summaries, and nothing in the frontend
        asks for either flag. The record kinds still exist in the table, so a
        later reader can have them back; what is gone is the API surface.
        """
        seg_info = self.context.get("seg_info", [])
        info = {}
        if "manifest" in seg_info or "pm" in seg_info:
            record = obj.get_processing_manifest_record()
            info["processing_manifest"] = record.content_js if record else None
        return info or None

    def get_subsegments(self, obj):
        # Segments nest a level or two at most, and only the section payload
        # renders them, so the per-node children() query is affordable here in a
        # way it is not for the section tree.
        return LSSegmentFatSerializer(
            obj.children(), many=True, context=self.context
        ).data


# --- sections ---------------------------------------------------------------


class LSSectionSerializer(serializers.ModelSerializer):
    """
    A section as a list entry or an ancestor.

    The field list is the frontend's `Section` plus the `SectionDetail` columns
    the old `__all__` carried and the batch listing reads. `subsections` is
    absent: this serializer never recurses, and the tree serializer is the one
    that does.
    """

    path_full = serializers.CharField()

    class Meta:
        model = LSSection
        fields = [
            "id",
            "path_id",
            "path_full",
            "order_key",
            "of_book",
            "title_html",
            "title_text",
            "level_type",
            "number_code",
            "pure_title",
            "content_hints",
            "first_real_content",
            "last_real_content",
        ]

    def to_representation(self, instance):
        data = super().to_representation(instance)

        if self.context.get("path_coded"):
            data["path_coded"] = _path_coded(instance, self.context)

        if self.context.get("real_content"):
            # `code` and `real_content` are what the batch listing adds: the
            # first and last actual paragraph of each section, and the pages they
            # sit on, so a caller can show a range without fetching the body.
            data["first_real_content"] = (
                LSContentSerializer(
                    instance.first_real_content, context=self.context
                ).data
                if instance.first_real_content
                else None
            )
            data["last_real_content"] = (
                LSContentSerializer(
                    instance.last_real_content, context=self.context
                ).data
                if instance.last_real_content
                else None
            )
            first_page = instance.first_page()
            last_page = instance.last_page()
            data["first_page"] = first_page.page_number if first_page else None
            data["last_page"] = last_page.page_number if last_page else None

        return data


class LSSectionFatSerializer(serializers.ModelSerializer):
    """The section being read."""

    path_full = serializers.CharField()
    ancestors = serializers.SerializerMethodField()
    info = serializers.SerializerMethodField()
    essentials = serializers.SerializerMethodField()
    findings = serializers.SerializerMethodField()
    pageinfo = serializers.SerializerMethodField()

    class Meta:
        model = LSSection
        fields = [
            "id",
            "path_full",
            "order_key",
            "path_id",
            "of_book",
            "title_html",
            "title_text",
            "level_type",
            "number_code",
            "pure_title",
            "content_hints",
            "first_real_content",
            "last_real_content",
            "info",
            "findings",
            "pageinfo",
            "ancestors",
            "essentials",
        ]

    def get_ancestors(self, obj):
        if not self.context.get("ancestors"):
            return None
        # ancestors() is root-to-self inclusive in django_ltree, which is what
        # the breadcrumb wants -- the section itself is the last crumb.
        return LSSectionSerializer(
            obj.ancestors(), many=True, context=self.context
        ).data

    def get_info(self, obj):
        """
        Only the processing manifest, for the same reason as the segments.

        The old serializer carried forty commented-out lines here, an abandoned
        attempt to serve findings out of the info record as well as out of the
        FindingContext models. The findings method below is the version that
        won; the dead branch does not come over.
        """
        sec_info = self.context.get("sec_info", [])
        info = {}
        if "manifest" in sec_info or "pm" in sec_info:
            record = obj.get_processing_manifest_record()
            info["processing_manifest"] = record.content_js if record else None
        return info or None

    def get_essentials(self, obj):
        if "essentials" not in self.context.get("sec_info", []):
            return None
        # in_block__isnull: a section's own digest, not one of its blocks'. Both
        # kinds point at the section, and the block ones are served per block.
        digest = obj.essentialdigests.filter(in_block__isnull=True).first()
        outline = obj.essentialoutlines.filter(in_block__isnull=True).first()
        return {
            "digest": EssentialDigestSerializer(digest).data if digest else None,
            "outline": EssentialOutlineSerializer(outline).data if outline else None,
        }

    def get_findings(self, obj):
        """
        The section's findings, in the four buckets the reader's panel expects.

        `contexts` are the grouped block-level findings, keyed by facet. The
        three `section_*` buckets are the findings produced by reading the whole
        section, keyed by facet within each.

        Section-level occurrences are selected by **`scope`**, not by
        `in_block=NULL`. `scope` is the field that says what level a finding sits
        at, and it is the only thing that will distinguish a segment-level
        finding from a section-level one when those arrive.
        """
        if "findings" not in self.context.get("sec_info", []):
            return None

        findings = {
            "contexts": {},
            "section_one": {},
            "section_few": {},
            "section_many": {},
        }

        for context in obj.findingcontexts.all():
            facet = (
                context.of_facet.machine_name_plural
                if context.of_facet
                else "unknown"
            )
            findings["contexts"].setdefault(facet, []).append(
                FindingContextFatSerializer(context, context=self.context).data
            )

        for occurrence in obj.findingoccurrences.all():
            if occurrence.scope != FindingOccurrence.Scope.SECTION:
                continue
            tag = occurrence.subquery_tag
            if tag not in ("section_one", "section_few", "section_many"):
                continue
            facet = (
                occurrence.of_facet.machine_name_plural
                if occurrence.of_facet
                else "unknown"
            )
            findings[tag].setdefault(facet, []).append(
                FindingOccurrenceSerializer(occurrence, context=self.context).data
            )

        return findings

    def get_pageinfo(self, obj):
        if not self.context.get("pageinfo"):
            return None
        return _pageinfo(
            obj.first_page(),
            obj.last_page(),
            obj.first_real_content,
            obj.last_real_content,
        )

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if self.context.get("path_coded"):
            data["path_coded"] = _path_coded(instance, self.context)
        return data


class LSSectionTreeSerializer(serializers.ModelSerializer):
    """
    One node of the table of contents.

    `subsections` recurses to the requested depth. **The recursion is over a map,
    not over queries**: the view builds `sections_by_parent` with one ordered
    fetch of the book's sections, and this reads it. Falling back to
    `children()` is one ltree query per node, and a real book has hundreds, so
    the fallback is correctness insurance for a single-node call rather than a
    path anything hot takes.
    """

    path_full = serializers.CharField()
    subsections = serializers.SerializerMethodField()
    question_answers = serializers.SerializerMethodField()
    conversations = serializers.SerializerMethodField()
    studynotes = serializers.SerializerMethodField()
    pageinfo = serializers.SerializerMethodField()
    info = serializers.SerializerMethodField()

    class Meta:
        model = LSSection
        fields = [
            "id",
            "path_id",
            "path_full",
            "title_text",
            "order_key",
            "level_type",
            "subsections",
            "question_answers",
            "conversations",
            "studynotes",
            "pageinfo",
            "info",
        ]

    def get_subsections(self, section):
        depth = int(self.context.get("depth", 0))
        if depth == 0:
            # Not [] -- the frontend's Section.subsections is `Section[] | null`,
            # and null is how it knows the depth ran out rather than that the
            # section is a leaf.
            return None

        deeper = self.context.copy()
        deeper["depth"] = depth - 1

        index = self.context.get("sections_by_parent")
        if index is not None:
            children = index.get(str(section.path_full), [])
        else:
            children = section.children().order_by("order_key", "path_id")

        return LSSectionTreeSerializer(children, many=True, context=deeper).data

    # The three study-reference keys: the reader's own material attached to
    # this section. Null when not asked for. See vault/studyrefs.py, and note
    # that the view must attach study_prefetches() or each of these is a query
    # per section.
    def get_question_answers(self, obj):
        return study_references(obj, self.context, "qas")

    def get_conversations(self, obj):
        return study_references(obj, self.context, "conversations")

    def get_studynotes(self, obj):
        return study_references(obj, self.context, "studynotes")

    def get_info(self, obj):
        if not self.context.get("pm"):
            return None

        # prefetched_manifest when the view set it up: one query for the whole
        # tree's manifests instead of one per section.
        if hasattr(obj, "prefetched_manifest"):
            record = obj.prefetched_manifest[0] if obj.prefetched_manifest else None
        else:
            record = obj.get_processing_manifest_record()

        return {"processing_manifest": record.content_js} if record else None

    def get_pageinfo(self, obj):
        if not self.context.get("pageinfo"):
            return None
        return _pageinfo(
            obj.first_page(),
            obj.last_page(),
            obj.first_real_content,
            obj.last_real_content,
        )

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if self.context.get("path_coded"):
            data["path_coded"] = _path_coded(instance, self.context)
        return data


# --- flows ------------------------------------------------------------------


class LSFlowSerializer(serializers.ModelSerializer):
    """
    A flow and its tree.

    LSFlow is one of the models that comes over only to keep this payload's
    shape; see vault/models/structure.py on what replaces it after phase C.
    """

    tree = serializers.SerializerMethodField()

    class Meta:
        model = LSFlow
        fields = ["name", "properties", "tree"]

    def get_tree(self, flow):
        tree_depth = int(self.context.get("tree_depth", 0))
        if tree_depth == 0:
            return None

        root = flow.root_section
        if root is None:
            # A flow with no root section is a broken book rather than an empty
            # one, but it must not take the whole structure call down with it.
            return None

        # Prefer the pooled instance: the view fetched every section once, with
        # its prefetches attached, and flow.root_section is a separate fetch
        # without them.
        pool = self.context.get("sections_pool")
        if pool and root.id in pool:
            root = pool[root.id]

        deeper = self.context.copy()
        deeper["depth"] = tree_depth
        return LSSectionTreeSerializer(root, context=deeper).data
