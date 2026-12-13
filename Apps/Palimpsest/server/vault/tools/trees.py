"""
Assembling the topic tree in Python rather than in the database.

django_ltree gives every Topic a `.children()`, but it is a fresh path-prefix
query each time -- so a recursive serializer walking the tree costs one query per
node, on every Study Home load. The whole forest is small, so it is cheaper and
simpler to fetch it once and stitch it together here.

The frontend depends on the shape this produces: stores/library.ts treats the
response as ROOTS and recurses into `children` itself. Returning a flat list of
every topic (each still carrying its children) does not error -- it silently
makes flattenedTopics visit every node once per ancestor, duplicating the topic
list. Hence roots_only.
Two trees, two columns, and they are not the same column.

A topic tree is indexed by `Topic.path`, the ltree column, because that is the
only path a topic has. A **section** tree is indexed by `LSSection.path_full`,
not by `path`: `path_full` is what the API addresses a section by and what the
frontend sends back, while `path` is a numeric positional index -- see the module
docstring of vault/models/structure.py. The section serializers walk the map
this builds by `path_full`, so indexing the other column would produce a tree
that is correctly shaped and addressed by strings nothing recognises.
"""

from collections import defaultdict


def index_by_parent(topics):
    """
    Map a parent's dotted path to its direct children, in `topics` order.

    `topics` must already be ordered by path for the children of each node to
    come out in tree order; Topic.Meta does that by default.
    """
    children = defaultdict(list)
    for topic in topics:
        labels = list(topic.path)
        if len(labels) > 1:
            children[".".join(labels[:-1])].append(topic)
    return children


def roots_only(topics):
    """The single-label topics, i.e. those with no parent."""
    return [topic for topic in topics if len(list(topic.path)) == 1]


def parent_path(topic):
    labels = list(topic.path)
    if len(labels) < 2:
        return None
    return ".".join(labels[:-1])


def index_sections_by_parent(sections):
    """
    Map a parent section's `path_full` to its direct children, in `sections`
    order, with `''` for the roots.

    `sections` must already be ordered by `order_key` then `path_full`, which is
    LSSection.Meta's ordering -- the children of each node then come out in
    reading order, because grouping a sorted sequence by parent preserves the
    order within each group.

    This is what keeps `/book/<mn>/structure/?tree_depth=5` to a bounded number
    of queries. Recursing with `children()` costs one path-prefix query per node,
    on every table-of-contents load, and a real book has hundreds of sections.
    One ordered fetch and this map replace all of it.

    The empty-string key is the roots, and it is not an accident of formatting:
    a root's `path_full` is a single label, so stripping its last label leaves
    nothing, and the flow serializer asks for `''` to start the walk.
    """
    children = defaultdict(list)
    for section in sections:
        path = str(section.path_full)
        parent = ".".join(path.split(".")[:-1]) if "." in path else ""
        children[parent].append(section)
    return children


def pool_by_id(rows):
    """{pk: row}, for a serializer that needs to look one up without a query."""
    return {row.pk: row for row in rows}
