"""
Materialising search blocks into stamped snippets.

A model cannot be handed rows. What it can be handed is material with a stamp
saying where it came from -- book, author, pages, section -- and the id of the
row it was made from, so that what comes back can be tied to the library again.

Three properties are tested here, and they are the three the two endpoints rely
on: **the stamp names the material's origin**, **a block that cannot be stamped
is dropped rather than sent unattributed**, and **the row id survives**, which is
the whole of the provenance until the real encode/decode design arrives.
"""

from django.test import TestCase

from vault.models import SearchBlock
from vault.tests import factories
from vault.tools.corpus import materialise


class MaterialiseTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.book = factories.make_book(sections=2)
        cls.section = cls.book.sections.get(path_full="main.ch1")
        cls.block = factories.make_search_block(cls.section)

    def test_the_stamp_names_where_the_material_came_from(self):
        snippet = materialise.materialise_searchblocks([self.block])[0]

        self.assertEqual(snippet.book_id, self.book.pk)
        self.assertEqual(snippet.book_title, self.book.title)
        self.assertEqual(snippet.author_name, self.book.by_author.full_name)
        self.assertEqual(snippet.section_path, "main.ch1")
        self.assertEqual(snippet.section_title, "Chapter 1")

        text = snippet.as_prompt_text()
        self.assertIn(self.book.title, text)
        self.assertIn("main.ch1", text)
        # The material follows the stamp, not the other way round.
        self.assertLess(text.index("Section Title"), text.index(snippet.text[:20]))

    def test_the_pages_the_block_spans_are_on_the_snippet(self):
        snippet = materialise.materialise_searchblocks([self.block])[0]
        contents = list(self.section.contents.order_by("order_key"))
        self.assertEqual(snippet.page_from, contents[0].first_page().page_number)
        self.assertEqual(snippet.page_to, contents[-1].last_page().page_number)

    def test_the_row_id_survives_as_the_provenance(self):
        snippet = materialise.materialise_searchblocks([self.block])[0]
        self.assertEqual(snippet.searchblock_id, self.block.pk)
        self.assertEqual(snippet.as_hit()["sb_id"], self.block.pk)

    def test_a_block_with_no_section_is_dropped(self):
        """
        It cannot be stamped, and an unstamped snippet is one an answer cannot
        cite. Dropping it is the honest answer; sending it unattributed is not.
        """
        orphan = SearchBlock.objects.create(
            order_key=0, text="A span of nobody's book.", language="en"
        )
        self.assertEqual(materialise.materialise_searchblocks([orphan]), [])

    def test_a_block_on_a_page_that_is_not_body_text_is_dropped(self):
        """
        A table of contents answers questions about the book's shape, not about
        its argument. The search operators apply this filter too; it is repeated
        in the materialiser because a picking branch never passed through one.
        """
        page = self.block.first_included.first_real_block.on_page()
        page.content_hints = {"category": "toc"}
        page.save(update_fields=["content_hints"])
        self.assertEqual(materialise.materialise_searchblocks([self.block]), [])

    def test_the_paragraph_marker_becomes_paragraphs(self):
        self.block.text = f"First.{materialise.PARAGRAPH_MARKER}Second."
        self.block.save(update_fields=["text"])
        snippet = materialise.materialise_searchblocks([self.block])[0]
        self.assertEqual(snippet.paragraphs, ["First.", "Second."])
        self.assertEqual(snippet.highlighted, "<p>First.</p><p>Second.</p>")

    def test_a_picked_block_ranks_nothing(self):
        """
        `rank` and `highlighted` come from a search. A reader who picked three
        chapters ranked nothing, and the snippet says so rather than inventing a
        score.
        """
        snippet = materialise.materialise_searchblocks([self.block])[0]
        self.assertEqual(snippet.rank, 0.0)

    def test_the_books_a_set_of_snippets_drew_on(self):
        other = factories.make_book(machine_name="other-book", abbrev="OB", sections=1)
        other_block = factories.make_search_block(
            other.sections.get(path_full="main.ch1")
        )
        snippets = materialise.materialise_searchblocks([self.block, other_block])
        self.assertEqual(materialise.books_of(snippets), sorted([self.book.pk, other.pk]))

    def test_the_context_keeps_the_order_it_was_given(self):
        other = factories.make_book(
            machine_name="second-book",
            abbrev="SB",
            # A title of its own: the factory's default is shared, and two books
            # with one title would make this assertion pass for nothing.
            title="A Louder Harbour",
            sections=1,
        )
        other_block = factories.make_search_block(
            other.sections.get(path_full="main.ch1")
        )
        context = materialise.as_context(
            materialise.materialise_searchblocks([other_block, self.block])
        )
        self.assertLess(context.index(other.title), context.index(self.book.title))

    def test_nothing_in_means_nothing_out(self):
        self.assertEqual(materialise.materialise_searchblocks([]), [])
        self.assertEqual(materialise.as_context([]), "")
