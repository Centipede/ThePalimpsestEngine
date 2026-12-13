"""
The corpus query vocabulary, as pydantic models.

A corpus arrives from the frontend as JSON and is validated here before anything
touches the database -- `OperatorNodeAdapter.validate_python` is the only door in.

The object kinds include four that belong to the study side (`qa`,
`conversation`, `conversation_turn`, `article`). They are kept in the vocabulary
deliberately: a query naming them must round-trip rather than fail validation,
because the frontend builds the same corpus object for both halves of the system.
What they cannot do here is resolve to rows. See `operators.STUDY_KINDS`.
"""

from typing import Annotated, Any, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

OperatorKind = Literal[
    "sequence",
    "union",
    "intersection",
    "conversion",
    "representation",
    "picking",
    "search_postgres_fts",
    "search_fuzzy_search",
    "search_semantic_vector",
]

ObjectKind = Literal[
    "author",
    "book",
    "section",
    "segment",
    "content",
    "section_inforecord",
    "segment_inforecord",
    "content_inforecord",
    "qa",
    "conversation",
    "conversation_turn",
    "article",
    "entity",
    "searchblock",
]

DataKind = Literal["entitylists", "querysets"]

ConversionKind = Literal["self", "children", "descendants", "parent", "ancestors"]


class ConversionOperator(BaseModel):
    op_kind: Literal["conversion"]
    conversion: ConversionKind = "self"
    input_types: List[ObjectKind]
    output_type: ObjectKind


class RepresentationOperator(BaseModel):
    op_kind: Literal["representation"]
    representation: DataKind = "entitylists"


# --- Picking: the user selects objects by hand ------------------------------


class PickedAuthor(BaseModel):
    obj_kind: Literal["author"]
    id: int
    abbrev: str


class PickedBook(BaseModel):
    obj_kind: Literal["book"]
    id: int
    abbrev: str
    machine_name: str
    author_abbrev: Optional[str] = None


class PickedSection(BaseModel):
    obj_kind: Literal["section"]
    id: int
    path_full: str
    path_coded: str
    book_abbrev: Optional[str] = None
    author_abbrev: Optional[str] = None


PickedObject = Annotated[
    Union[PickedAuthor, PickedBook, PickedSection],
    Field(discriminator="obj_kind"),
]

PickStrategy = Literal["include", "exclude"]
PickExpansion = Literal["self", "children", "descendants"]
PickProperties = Literal[
    "section_representation_v1",
    "section_summaries_v1",
    "section_entities_v1",
    "contents",
    "contents_summaries_v1",
    "contents_entities_v1",
]


class PickingStep(BaseModel):
    strategy: PickStrategy
    expansion: PickExpansion = "self"
    properties: PickProperties = "contents"
    selection: List[PickedObject]


class PickingOperator(BaseModel):
    op_kind: Literal["picking"]
    steps: List[PickingStep]


# --- Search: how to look inside the current scope ---------------------------


class SearchOperatorBase(BaseModel):
    input_types: List[ObjectKind]
    output_type: ObjectKind
    num_results: Optional[int] = Field(
        default=100,
        ge=1,
        le=1000,
        description="Number of results to return. Recommended range: 5-20.",
    )
    incl_n_before: Optional[int] = Field(
        default=0,
        ge=0,
        le=10,
        description="Surrounding items to include before each result.",
    )
    incl_n_after: Optional[int] = Field(
        default=0,
        ge=0,
        le=10,
        description="Surrounding items to include after each result.",
    )


class SearchPostgresFTS(SearchOperatorBase):
    op_kind: Literal["search_postgres_fts"]
    fts_style: Literal["plain", "phrase", "raw", "websearch"] = Field(default="plain")
    query: str


class SearchFuzzySearch(SearchOperatorBase):
    """Validated, and refused at evaluation: see the package docstring."""

    op_kind: Literal["search_fuzzy_search"]
    query: str
    within_levenshtein_dist: int = Field(
        default=5,
        ge=0,
        le=50,
        description="Maximum Levenshtein distance. Too high will exact a penalty.",
    )


class SearchSemanticVector(SearchOperatorBase):
    """Validated, and refused at evaluation: see the package docstring."""

    op_kind: Literal["search_semantic_vector"]
    query: str
    embedding_model: Optional[Literal["openai_embed"]] = None


# --- Higher-order operators -------------------------------------------------


class SequenceOperator(BaseModel):
    op_kind: Literal["sequence"]
    group_name: Optional[str] = None
    group_purpose: Optional[str] = None
    operators: List["OperatorNode"]


class UnionOperator(BaseModel):
    op_kind: Literal["union"]
    group_name: Optional[str] = None
    group_purpose: Optional[str] = None
    operators: List["OperatorNode"]


class IntersectionOperator(BaseModel):
    op_kind: Literal["intersection"]
    group_name: Optional[str] = None
    group_purpose: Optional[str] = None
    operators: List["OperatorNode"]


OperatorNode = Annotated[
    Union[
        SequenceOperator,
        UnionOperator,
        PickingOperator,
        IntersectionOperator,
        ConversionOperator,
        RepresentationOperator,
        SearchPostgresFTS,
        SearchFuzzySearch,
        SearchSemanticVector,
    ],
    Field(discriminator="op_kind"),
]

OperatorNodeAdapter = TypeAdapter(OperatorNode)

SequenceOperator.model_rebuild()
UnionOperator.model_rebuild()
IntersectionOperator.model_rebuild()


# --- Data flowing between operators -----------------------------------------
#
# Two representations of the same thing. Ids survive serialization and are what
# a union or intersection is cheap over; querysets are what a search needs as
# its scope. `RepresentationOperator` converts between them.

ENTITY_LIST_FIELDS = (
    "author_ids",
    "book_ids",
    "section_ids",
    "segment_ids",
    "content_ids",
    "section_inforecord_ids",
    "segment_inforecord_ids",
    "content_inforecord_ids",
    "qa_ids",
    "conversation_ids",
    "conversation_turn_ids",
    "article_ids",
    "entity_ids",
    "searchblock_ids",
)

QUERYSET_FIELDS = tuple(
    name.removesuffix("_ids") + "_qs" for name in ENTITY_LIST_FIELDS
)


class EntityListsData(BaseModel):
    data_kind: Literal["entitylists"]

    author_ids: List[int] = Field(default_factory=list)
    book_ids: List[int] = Field(default_factory=list)
    section_ids: List[int] = Field(default_factory=list)
    segment_ids: List[int] = Field(default_factory=list)
    content_ids: List[int] = Field(default_factory=list)

    section_inforecord_ids: List[int] = Field(default_factory=list)
    segment_inforecord_ids: List[int] = Field(default_factory=list)
    content_inforecord_ids: List[int] = Field(default_factory=list)

    qa_ids: List[int] = Field(default_factory=list)
    conversation_ids: List[int] = Field(default_factory=list)
    conversation_turn_ids: List[int] = Field(default_factory=list)

    article_ids: List[int] = Field(default_factory=list)
    entity_ids: List[int] = Field(default_factory=list)

    searchblock_ids: List[int] = Field(default_factory=list)


class QuerysetsData(BaseModel):
    # Django querysets are not pydantic-shaped, and are not meant to be: this
    # model is a labelled bag that happens to travel through the same graph.
    model_config = ConfigDict(arbitrary_types_allowed=True)

    data_kind: Literal["querysets"]

    author_qs: Any = None
    book_qs: Any = None
    section_qs: Any = None
    segment_qs: Any = None
    content_qs: Any = None
    section_inforecord_qs: Any = None
    segment_inforecord_qs: Any = None
    content_inforecord_qs: Any = None
    qa_qs: Any = None
    conversation_qs: Any = None
    conversation_turn_qs: Any = None
    article_qs: Any = None
    entity_qs: Any = None
    searchblock_qs: Any = None


DataNode = Annotated[
    Union[EntityListsData, QuerysetsData], Field(discriminator="data_kind")
]
