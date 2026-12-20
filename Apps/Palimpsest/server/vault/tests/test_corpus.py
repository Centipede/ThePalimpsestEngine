"""
The corpus query evaluator.

A corpus arrives from the frontend as JSON, is validated into an operator tree,
and is then evaluated one node at a time. Three properties matter here:

  * **validation is the only door in**, so a malformed corpus never reaches the
    database;
  * **the study object kinds pass through untouched** -- their ids survive a
    round trip even though nothing here can resolve them to rows, because the
    frontend builds the same corpus object for both halves of the system;
  * **the two unmigrated search operators refuse rather than return nothing.**
    An empty result would read as "the corpus contains no match", which is a lie
    about the library.
"""

from django.test import SimpleTestCase, TestCase
from pydantic import ValidationError

from vault.tests import factories
from vault.tools.corpus import operators
from vault.tools.corpus.types import (
    ConversionOperator,
    EntityListsData,
    QuerysetsData,
    RepresentationOperator,
)


def picking(selection, *, expansion="self", properties="contents", strategy="include"):
    return {
        "op_kind": "picking",
        "steps": [
            {
                "strategy": strategy,
                "expansion": expansion,
                "properties": properties,
                "selection": selection,
            }
        ],
    }


class ValidationTests(SimpleTestCase):
    def test_a_corpus_is_validated_before_anything_touches_the_database(self):
        node = operators.parse(
            picking([{"obj_kind": "book", "id": 1, "abbrev": "QH", "machine_name": "qh"}])
        )
        self.assertEqual(node.op_kind, "picking")

    def test_an_unknown_operator_kind_is_refused(self):
        with self.assertRaises(ValidationError):
            operators.parse({"op_kind": "telepathy"})

    def test_a_picked_book_without_a_machine_name_is_refused(self):
        with self.assertRaises(ValidationError):
            operators.parse(picking([{"obj_kind": "book", "id": 1, "abbrev": "QH"}]))


class NotMigratedTests(SimpleTestCase):
    def test_fuzzy_search_refuses_with_a_reason(self):
        node = operators.parse(
            {
                "op_kind": "search_fuzzy_search",
                "query": "hyde",
                "input_types": ["section"],
                "output_type": "content",
            }
        )
        with self.assertRaises(operators.NotMigrated) as caught:
            operators.evaluate(node)
        self.assertIn("Fuzzy search", str(caught.exception))

    def test_semantic_search_refuses_with_a_reason(self):
        node = operators.parse(
            {
                "op_kind": "search_semantic_vector",
                "query": "hyde",
                "input_types": ["section"],
                "output_type": "content",
            }
        )
        with self.assertRaises(operators.NotMigrated) as caught:
            operators.evaluate(node)
        self.assertIn("embedding model", str(caught.exception))


class StudyKindTests(SimpleTestCase):
    def test_study_ids_survive_a_merge(self):
        left = EntityListsData(data_kind="entitylists", qa_ids=[1, 2])
        right = EntityListsData(data_kind="entitylists", qa_ids=[2, 3])
        merged = operators.merge_entity_lists([left, right], "union")
        self.assertEqual(merged.qa_ids, [1, 2, 3])

    def test_study_ids_do_not_resolve_to_a_queryset(self):
        """
        Not an error: the `study` app simply is not in this backend. The ids
        travel, and the queryset slot stays None -- which is how a search knows
        it has no scope of that kind rather than an empty one.
        """
        resolved = operators.eval_representation(
            RepresentationOperator(op_kind="representation", representation="querysets"),
            EntityListsData(data_kind="entitylists", qa_ids=[1, 2]),
        )
        self.assertIsNone(resolved.qa_qs)
        self.assertIsNone(resolved.conversation_qs)
        self.assertIsNone(resolved.article_qs)


class EvaluationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.book = factories.make_book(sections=2)
        cls.other = factories.make_book(
            machine_name="other-book", abbrev="OB", sections=1
        )

    def picked_book(self, book):
        return {
            "obj_kind": "book",
            "id": book.pk,
            "abbrev": book.abbrev,
            "machine_name": book.machine_name,
        }

    def test_picking_a_book_with_descendants_reaches_every_section(self):
        result = operators.evaluate(
            operators.parse(
                picking([self.picked_book(self.book)], expansion="descendants")
            )
        )
        self.assertEqual(
            set(result.section_ids), {s.pk for s in self.book.sections.all()}
        )

    def test_picking_with_children_reaches_only_the_flow_roots(self):
        """
        `path_full` at depth 1 -- a book's top-level sections, not every section
        in it.
        """
        result = operators.evaluate(
            operators.parse(
                picking([self.picked_book(self.book)], expansion="children")
            )
        )
        self.assertEqual(
            [str(s.path_full) for s in self.book.sections.filter(pk__in=result.section_ids)],
            ["main"],
        )

    def test_an_exclude_step_takes_a_book_back_out(self):
        graph = {
            "op_kind": "picking",
            "steps": [
                {
                    "strategy": "include",
                    "expansion": "descendants",
                    "properties": "contents",
                    "selection": [
                        self.picked_book(self.book),
                        self.picked_book(self.other),
                    ],
                },
                {
                    "strategy": "exclude",
                    "expansion": "descendants",
                    "properties": "contents",
                    "selection": [self.picked_book(self.other)],
                },
            ],
        }
        result = operators.evaluate(operators.parse(graph))
        self.assertEqual(
            set(result.section_ids), {s.pk for s in self.book.sections.all()}
        )

    def test_the_contents_property_collects_the_blocks(self):
        result = operators.evaluate(
            operators.parse(
                picking([self.picked_book(self.book)], expansion="descendants")
            )
        )
        self.assertEqual(len(result.content_ids), 4)

    def test_conversion_to_sections_is_idempotent_on_sections(self):
        sections = EntityListsData(
            data_kind="entitylists",
            section_ids=[self.book.sections.get(path_full="main.ch1").pk],
        )
        result = operators.eval_conversion(
            ConversionOperator(
                op_kind="conversion",
                conversion="self",
                input_types=["section"],
                output_type="section",
            ),
            sections,
        )
        self.assertEqual(result.section_ids, sections.section_ids)

    def test_descendants_of_a_section_include_the_section(self):
        """
        A corpus naming a chapter means the chapter and everything in it, which
        is not what ltree's descendants() alone returns.
        """
        root = self.book.sections.get(path_full="main")
        result = operators.eval_conversion(
            ConversionOperator(
                op_kind="conversion",
                conversion="descendants",
                input_types=["section"],
                output_type="section",
            ),
            EntityListsData(data_kind="entitylists", section_ids=[root.pk]),
        )
        self.assertIn(root.pk, result.section_ids)
        self.assertEqual(len(result.section_ids), 3)

    def test_the_whole_search_path_runs_end_to_end(self):
        """
        Picking -> conversion -> representation -> full-text search, which is the
        one shape `/search/corpus/` builds. The expression finds nothing because
        the fixture leaves search_pg_fts NULL -- what is being tested is that
        every operator hands the next one something it can use.
        """
        from vault.tools.corpus.types import (
            SearchPostgresFTS,
            SequenceOperator,
        )

        graph = SequenceOperator(
            op_kind="sequence",
            operators=[
                operators.parse(
                    picking([self.picked_book(self.book)], expansion="descendants")
                ),
                ConversionOperator(
                    op_kind="conversion",
                    conversion="descendants",
                    input_types=["author", "book", "section"],
                    output_type="section",
                ),
                RepresentationOperator(
                    op_kind="representation", representation="querysets"
                ),
                SearchPostgresFTS(
                    op_kind="search_postgres_fts",
                    query="harbour",
                    input_types=["section"],
                    output_type="content",
                ),
            ],
        )
        result = operators.evaluate(graph)
        self.assertIsInstance(result, QuerysetsData)
        self.assertIsNotNone(result.content_qs)
        # Evaluating the queryset is what proves the SQL is valid.
        self.assertEqual(list(result.content_qs), [])

    def test_a_search_with_no_section_scope_answers_nothing(self):
        from vault.tools.corpus.types import SearchPostgresFTS

        result = operators.eval_search_postgres_fts(
            SearchPostgresFTS(
                op_kind="search_postgres_fts",
                query="harbour",
                input_types=["section"],
                output_type="content",
            ),
            QuerysetsData(data_kind="querysets"),
        )
        self.assertIsNone(result.content_qs)

    def test_section_queryset_from_resolves_a_whole_corpus(self):
        picked = operators.evaluate(
            operators.parse(picking([self.picked_book(self.book)], expansion="self"))
        )
        sections = operators.section_queryset_from(picked)
        self.assertEqual(sections.count(), self.book.sections.count())


class CompletionTests(SimpleTestCase):
    """
    **The engine completes a graph that omits the steps to search blocks.**

    The reading UI sends a union of branches and a branch may be a picking
    operator and nothing else -- "these three chapters" -- so the engine says the
    rest rather than rejecting the graph. See the graph methodology, section 7.
    """

    def searching_branch(self):
        """A branch that already reaches search blocks, as the dialog builds it."""
        return {
            "op_kind": "sequence",
            "group_purpose": "searching",
            "operators": [
                picking([{"obj_kind": "author", "id": 1, "abbrev": "AW"}]),
                {
                    "op_kind": "conversion",
                    "conversion": "descendants",
                    "input_types": ["author", "book", "section"],
                    "output_type": "section",
                },
                {"op_kind": "representation", "representation": "querysets"},
                {
                    "op_kind": "search_postgres_fts",
                    "query": "harbour",
                    "input_types": ["section"],
                    "output_type": "searchblock",
                },
            ],
        }

    def picking_branch(self):
        return {
            "op_kind": "sequence",
            "group_purpose": "picking",
            "operators": [picking([{"obj_kind": "author", "id": 1, "abbrev": "AW"}])],
        }

    def test_a_picking_only_sequence_gets_the_steps_appended(self):
        node = operators.complete_for_searchblocks(
            operators.parse(self.picking_branch())
        )
        self.assertEqual(
            [op.op_kind for op in node.operators],
            ["picking", "conversion", "conversion", "representation"],
        )
        self.assertEqual(node.operators[-2].output_type, "searchblock")

    def test_a_graph_that_already_reaches_search_blocks_is_left_alone(self):
        before = self.searching_branch()
        node = operators.complete_for_searchblocks(operators.parse(before))
        self.assertEqual(len(node.operators), len(before["operators"]))

    def test_each_branch_of_a_union_is_completed_on_its_own(self):
        """
        Completing the union as a whole would merge a search branch's blocks
        with a picking branch's sections and then convert the merged thing to
        sections, discarding every hit the search found. So the steps go inside
        the branches that need them, and nowhere else.
        """
        node = operators.complete_for_searchblocks(
            operators.parse(
                {
                    "op_kind": "union",
                    "operators": [self.picking_branch(), self.searching_branch()],
                }
            )
        )
        self.assertEqual(node.op_kind, "union")
        completed, untouched = node.operators
        self.assertEqual(len(completed.operators), 4)
        self.assertEqual(len(untouched.operators), 4)
        self.assertEqual(untouched.operators[-1].op_kind, "search_postgres_fts")

    def test_a_bare_picking_operator_is_wrapped_in_a_sequence(self):
        node = operators.complete_for_searchblocks(
            operators.parse(picking([{"obj_kind": "author", "id": 1, "abbrev": "AW"}]))
        )
        self.assertEqual(node.op_kind, "sequence")
        self.assertEqual(node.operators[0].op_kind, "picking")
        self.assertEqual(len(node.operators), 4)

    def test_a_chain_that_converts_away_again_is_not_counted(self):
        """
        `yields_searchblocks` reads the **last** declaring step. A sequence that
        reaches search blocks and then converts onwards to sections has moved
        away, and needs completing like any other.
        """
        node = operators.parse(
            {
                "op_kind": "sequence",
                "operators": [
                    {
                        "op_kind": "conversion",
                        "conversion": "descendants",
                        "input_types": ["section"],
                        "output_type": "searchblock",
                    },
                    {
                        "op_kind": "conversion",
                        "conversion": "self",
                        "input_types": ["section"],
                        "output_type": "section",
                    },
                ],
            }
        )
        self.assertFalse(operators.yields_searchblocks(node))

    def test_a_representation_step_does_not_hide_what_a_chain_produces(self):
        node = operators.parse(
            {
                "op_kind": "sequence",
                "operators": [
                    {
                        "op_kind": "conversion",
                        "conversion": "descendants",
                        "input_types": ["section"],
                        "output_type": "searchblock",
                    },
                    {"op_kind": "representation", "representation": "querysets"},
                ],
            }
        )
        self.assertTrue(operators.yields_searchblocks(node))


class ConversionCompletesItsInputTests(TestCase):
    """
    **Conversion is given querysets and inserts the missing step itself.**

    It used to refuse and tell the caller to add a representation operator,
    while `merge_querysets` inserted the mirror-image step without a word. The
    methodology called that inconsistency outstanding work; the two agree now.
    """

    @classmethod
    def setUpTestData(cls):
        cls.book = factories.make_book(sections=2)

    def test_querysets_are_converted_rather_than_refused(self):
        sections = operators.eval_representation(
            RepresentationOperator(op_kind="representation", representation="querysets"),
            EntityListsData(
                data_kind="entitylists",
                section_ids=[s.pk for s in self.book.sections.all()],
            ),
        )
        result = operators.eval_conversion(
            ConversionOperator(
                op_kind="conversion",
                conversion="self",
                input_types=["section"],
                output_type="section",
            ),
            sections,
        )
        self.assertEqual(
            set(result.section_ids), {s.pk for s in self.book.sections.all()}
        )
