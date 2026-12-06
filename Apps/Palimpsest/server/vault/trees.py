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
