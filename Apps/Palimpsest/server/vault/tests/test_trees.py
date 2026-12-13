"""
Tests for the topic tree assembly.

This is the one piece of library logic whose failure mode is silent. If the
?tree=1 endpoint returns every topic instead of only the roots, nothing errors:
the library store recurses into `children` itself, so each node gets visited once
per ancestor and `flattenedTopics` quietly fills with duplicates. The frontend
looks almost right, which is the worst kind of wrong.

SimpleTestCase and unsaved instances throughout -- these are pure functions over
ltree paths, so none of this needs a database.
"""

from django.test import SimpleTestCase

from vault.tools import trees
from vault.models import Topic


def topic(path, name=None):
    """An unsaved Topic. pk is set so the parent-id mapping has something to key on."""
    return Topic(id=abs(hash(path)) % 100000, path=path, name=name or path)


class RootsOnlyTests(SimpleTestCase):
    def test_single_label_paths_are_roots(self):
        forest = [topic("philosophy"), topic("history")]
        self.assertEqual([t.name for t in trees.roots_only(forest)], ["philosophy", "history"])

    def test_descendants_are_not_roots(self):
        forest = [topic("philosophy"), topic("philosophy.ethics"), topic("philosophy.ethics.kant")]
        self.assertEqual([t.name for t in trees.roots_only(forest)], ["philosophy"])

    def test_a_forest_can_have_several_roots(self):
        forest = [topic("a"), topic("a.one"), topic("b"), topic("b.one"), topic("c")]
        self.assertEqual([t.name for t in trees.roots_only(forest)], ["a", "b", "c"])

    def test_empty_forest(self):
        self.assertEqual(trees.roots_only([]), [])

    def test_an_orphan_subtree_contributes_no_root(self):
        # A deep path whose ancestors are absent: it is still not a root, so it
        # drops out of the tree response entirely rather than being promoted.
        self.assertEqual(trees.roots_only([topic("a.b.c")]), [])


class IndexByParentTests(SimpleTestCase):
    def test_children_are_grouped_under_their_parent_path(self):
        forest = [topic("a"), topic("a.one"), topic("a.two"), topic("b")]
        index = trees.index_by_parent(forest)
        self.assertEqual([t.name for t in index["a"]], ["a.one", "a.two"])
        self.assertNotIn("b", index)

    def test_grandchildren_key_on_the_immediate_parent_only(self):
        forest = [topic("a"), topic("a.one"), topic("a.one.deep")]
        index = trees.index_by_parent(forest)
        self.assertEqual([t.name for t in index["a"]], ["a.one"])
        self.assertEqual([t.name for t in index["a.one"]], ["a.one.deep"])

    def test_input_order_is_preserved_within_a_parent(self):
        # Topic.Meta orders by path, and that ordering is what the frontend
        # renders, so the index must not reshuffle siblings.
        forest = [topic("a"), topic("a.zebra"), topic("a.alpha")]
        self.assertEqual([t.name for t in trees.index_by_parent(forest)["a"]], ["a.zebra", "a.alpha"])

    def test_roots_never_appear_as_children(self):
        index = trees.index_by_parent([topic("a"), topic("b")])
        self.assertEqual(dict(index), {})


class ParentPathTests(SimpleTestCase):
    def test_root_has_no_parent(self):
        self.assertIsNone(trees.parent_path(topic("philosophy")))

    def test_child_reports_its_parent(self):
        self.assertEqual(trees.parent_path(topic("philosophy.ethics")), "philosophy")

    def test_deep_child_reports_only_its_immediate_parent(self):
        self.assertEqual(
            trees.parent_path(topic("philosophy.ethics.kant")), "philosophy.ethics"
        )


class EveryTopicIsReachableTests(SimpleTestCase):
    """
    The property that actually matters: walking down from the roots through the
    index must reach every topic exactly once. That is what the API promises and
    what the duplicate-filled failure mode violates.
    """

    def test_full_forest_is_covered_exactly_once(self):
        forest = [
            topic("philosophy"),
            topic("philosophy.ethics"),
            topic("philosophy.ethics.kant"),
            topic("philosophy.logic"),
            topic("history"),
            topic("history.rome"),
        ]
        index = trees.index_by_parent(forest)

        seen = []

        def walk(nodes):
            for node in nodes:
                seen.append(node.name)
                walk(index.get(str(node.path), []))

        walk(trees.roots_only(forest))

        self.assertEqual(len(seen), len(forest), "every topic exactly once")
        self.assertEqual(sorted(seen), sorted(t.name for t in forest))
