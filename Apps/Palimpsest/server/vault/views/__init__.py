"""
Every view in the vault, grouped by what it serves.

    library      authors, topics, books
    structure    the table of contents, the sections, the section being read
    facets       the facet editor
    findings     the groups and the mentions inside them
    identities   who a group turned out to be
    candidates   proposals awaiting a verdict
    maintenance  the three staff endpoints this backend can answer
    search       corpus full-text search
    lookups      Wikidata
    filters      query-parameter filters more than one of them shares

Re-exported here so `vault.urls` names one module, and so this file is the one
place that lists everything.
"""

from vault.views.candidates import FindingCandidateViewSet
from vault.views.facets import FacetApplicationViewSet, FacetQueryViewSet
from vault.views.findings import (
    FindingContextViewSet,
    FindingOccurrenceNestedCreateView,
    FindingOccurrenceViewSet,
)
from vault.views.identities import FoundIdentityViewSet
from vault.views.library import AuthorViewSet, BookViewSet, TopicViewSet
from vault.views.lookups import LookupWikidataView
from vault.views.maintenance import (
    SectionActiveBackgroundTaskView,
    SectionEssentialsPyramidStatusView,
    SectionRemoveRecordsView,
    SectionStartEssentialsPyramidView,
    SectionStartGatherInfoView,
)
from vault.views.search import SearchCorpusView
from vault.views.structure import (
    BookSectionInfoRecordsView,
    BookSectionSurroundingContentView,
    BookSectionView,
    BookStructureView,
    SectionBatchView,
)

__all__ = [
    "AuthorViewSet",
    "BookSectionInfoRecordsView",
    "BookSectionSurroundingContentView",
    "BookSectionView",
    "BookStructureView",
    "BookViewSet",
    "FacetApplicationViewSet",
    "FacetQueryViewSet",
    "FindingCandidateViewSet",
    "FindingContextViewSet",
    "FindingOccurrenceNestedCreateView",
    "FindingOccurrenceViewSet",
    "FoundIdentityViewSet",
    "LookupWikidataView",
    "SearchCorpusView",
    "SectionActiveBackgroundTaskView",
    "SectionBatchView",
    "SectionEssentialsPyramidStatusView",
    "SectionRemoveRecordsView",
    "SectionStartEssentialsPyramidView",
    "SectionStartGatherInfoView",
    "TopicViewSet",
]
