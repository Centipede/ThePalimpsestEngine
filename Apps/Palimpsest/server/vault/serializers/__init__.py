"""
Every serializer in the vault, grouped by what it serializes.

The package replaced a single module for the reason the models did: the old
project's one file reached 620 lines across four concerns, and the import graph
inside it was not visible. Here it is, and it runs one way only:

    essentials  facets          (models only)
        |          |
        +----> findings         (facets)
                  |
        +----> structure        (essentials, findings, compat)
        |
    library                     (facets, compat, tools.paths)
    background                  (models only)

Re-exported here so `from vault.serializers import BookSerializer` keeps
working, and so this file is the one place that lists everything.
"""

from vault.serializers.background import (
    BackgroundJobSerializer,
    BackgroundTaskSerializer,
)
from vault.serializers.essentials import (
    EssentialApplicationSerializer,
    EssentialDigestDetailSerializer,
    EssentialDigestSerializer,
    EssentialOutlineSerializer,
)
from vault.serializers.facets import (
    FacetApplicationSerializer,
    FacetQueryBriefSerializer,
    FacetQuerySerializer,
)
from vault.serializers.findings import (
    FindingCandidateBriefSerializer,
    FindingCandidateSerializer,
    FindingContextBriefSerializer,
    FindingContextFatSerializer,
    FindingContextSerializer,
    FindingContextWriteSerializer,
    FindingOccurrenceSerializer,
    FoundIdentityBriefSerializer,
    FoundIdentityRelatedField,
    FoundIdentityRowSerializer,
    FoundIdentitySerializer,
    FoundIdentityTinySerializer,
    InBookSerializer,
    InSectionSerializer,
)
from vault.serializers.library import (
    AuthorSerializer,
    BookSerializer,
    TopicSerializer,
    TopicUpdateSerializer,
)
from vault.serializers.structure import (
    LSContentFatSerializer,
    LSContentSerializer,
    LSFlowSerializer,
    LSSectionFatSerializer,
    LSSectionSerializer,
    LSSectionTreeSerializer,
    LSSegmentFatSerializer,
    LSSegmentSerializer,
)

__all__ = [
    "AuthorSerializer",
    "BackgroundJobSerializer",
    "BackgroundTaskSerializer",
    "BookSerializer",
    "EssentialApplicationSerializer",
    "EssentialDigestDetailSerializer",
    "EssentialDigestSerializer",
    "EssentialOutlineSerializer",
    "FacetApplicationSerializer",
    "FacetQueryBriefSerializer",
    "FacetQuerySerializer",
    "FindingCandidateBriefSerializer",
    "FindingCandidateSerializer",
    "FindingContextBriefSerializer",
    "FindingContextFatSerializer",
    "FindingContextSerializer",
    "FindingContextWriteSerializer",
    "FindingOccurrenceSerializer",
    "FoundIdentityBriefSerializer",
    "FoundIdentityRelatedField",
    "FoundIdentityRowSerializer",
    "FoundIdentitySerializer",
    "FoundIdentityTinySerializer",
    "InBookSerializer",
    "InSectionSerializer",
    "LSContentFatSerializer",
    "LSContentSerializer",
    "LSFlowSerializer",
    "LSSectionFatSerializer",
    "LSSectionSerializer",
    "LSSectionTreeSerializer",
    "LSSegmentFatSerializer",
    "LSSegmentSerializer",
    "TopicSerializer",
    "TopicUpdateSerializer",
]
