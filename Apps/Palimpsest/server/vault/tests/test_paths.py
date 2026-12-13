"""
Coded paths and page-range formatting.

Two unrelated jobs in one module because both are about turning the database's
own numbering into something a reader recognises.

The coded-path half has one property worth testing: `coded_path_map` must agree
with `LSSection.full_path_coded()` **exactly**. They are two implementations of
the same walk -- one batched for a page of sections, one per row -- and a
disagreement between them shows up as a plausible, wrong chapter number beside a
search hit.
"""

from django.test import SimpleTestCase, TestCase

from vault.tests import factories
from vault.tools.paths import (
    coded_path_map,
    format_numbers_as_ranges,
    format_pagenames_as_ranges,
    numbers_to_ranges,
)


class NumberRangeTests(SimpleTestCase):
    def test_consecutive_numbers_collapse_into_a_range(self):
        # A generator, so the formatter can consume it without building a list.
        self.assertEqual(
            list(numbers_to_ranges([1, 2, 3, 7, 9, 10])), [(1, 3), (7, 7), (9, 10)]
        )

    def test_formatting_prints_a_single_number_alone(self):
        self.assertEqual(format_numbers_as_ranges([1, 2, 3, 7, 9, 10]), "1-3, 7, 9-10")

    def test_an_empty_list_formats_as_an_empty_string(self):
        self.assertEqual(format_numbers_as_ranges([]), "")

    def test_unsorted_input_is_sorted_first(self):
        self.assertEqual(format_numbers_as_ranges([3, 1, 2]), "1-3")

    def test_duplicates_do_not_break_a_run(self):
        self.assertEqual(format_numbers_as_ranges([1, 2, 2, 3]), "1-3")

    def test_roman_page_names_sort_before_arabic_and_never_join_them(self):
        """
        Front matter is numbered in roman, the body in arabic, and 'xii, 1-3' is
        the only reading of them that is not nonsense. A formatter that treated
        the names as opaque strings would print '1-3, iv, xii'; one that coerced
        them to integers would fail.
        """
        self.assertEqual(
            format_pagenames_as_ranges(["3", "1", "2", "xii", "7", "iv"]),
            "iv, xii, 1-3, 7",
        )


class CodedPathMapTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.book = factories.make_book(sections=2)
        cls.sections = list(cls.book.sections.order_by("order_key"))

    def test_the_map_agrees_with_the_models_own_walk(self):
        mapped = coded_path_map(self.sections)
        for section in self.sections:
            with self.subTest(path_full=str(section.path_full)):
                self.assertEqual(mapped[section.pk], section.full_path_coded())

    def test_a_chapter_is_labelled_by_the_authors_own_numbering(self):
        chapter = self.book.sections.get(path_full="main.ch1")
        self.assertEqual(coded_path_map([chapter])[chapter.pk], "Chapter 1")

    def test_an_empty_list_costs_no_queries(self):
        with self.assertNumQueries(0):
            self.assertEqual(coded_path_map([]), {})
