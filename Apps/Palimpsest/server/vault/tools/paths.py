"""
Coded section paths, and page numbers as readable ranges.

Two unrelated jobs, together because both turn a set of database rows into the
short string a reader sees in a list.

`coded_path_map` is the one with a trap in it, and the trap is that it must agree
with `LSSection.full_path_coded()` exactly. Read that method before changing
anything here.
"""

import itertools


def coded_path_map(sections):
    """
    {section.pk: '3.4.2'} for many sections, in one query.

    `LSSection.full_path_coded()` walks `ancestors()`, which is one ltree query
    per section -- so a page of forty candidate rows costs forty queries just to
    label them. This resolves a whole page from a single fetch.

    It has to agree with that method exactly, or the same section gets one label
    in a search hit and another in a candidate row. So it reproduces the method
    rather than the ltree definition of an ancestor: the rows that *exist* for
    this section's path prefixes, shortest first, minus the first one -- which is
    how `ancestors()[1:]` drops the root.

    The distinction matters for a section whose own path is a single label while
    the table also holds a row with an **empty** path: ltree treats that empty
    path as an ancestor of everything, and `ancestors()` duly returns it. So the
    empty path is included in the lookup deliberately.

    Each surviving ancestor contributes its `number_code`, or its `path_id` when
    it has no code. Note that the labels come from TreeModel's `path` column,
    which is a numeric positional index and a different column from `path_full`
    -- see the module docstring of vault/models/structure.py.
    """
    from vault.models import LSSection

    sections = [s for s in sections if s is not None]
    if not sections:
        return {}

    # Every path that could be an ancestor of one of these sections, as the
    # dotted strings ltree stores. The empty path is in `wanted` deliberately.
    prefixes, wanted = {}, {""}
    for section in sections:
        labels = [str(label) for label in section.path]
        own = [""] + [".".join(labels[:n]) for n in range(1, len(labels) + 1)]
        prefixes[section.pk] = own
        wanted.update(own)

    # One query for the whole page. Asking by path rather than by book also keeps
    # an ancestor that happens to sit outside the book, which ancestors() would
    # have found.
    codes = {
        str(path): (number_code or path_id)
        for path, number_code, path_id in LSSection.objects.filter(
            path__in=sorted(wanted)
        ).values_list("path", "number_code", "path_id")
    }

    coded = {}
    for pk, own in prefixes.items():
        # Shortest first is path order for the prefixes of a single chain, so
        # this is the sequence ancestors() yields; [1:] drops the root exactly
        # as full_path_coded() does.
        found = [codes[prefix] for prefix in own if prefix in codes]
        coded[pk] = ".".join(found[1:])
    return coded


def numbers_to_ranges(numbers):
    """[1,2,3,7,9,10] -> [(1,3), (7,7), (9,10)]. Sorted first; duplicates fold."""
    numbers = sorted(set(numbers))
    for _, group in itertools.groupby(enumerate(numbers), lambda pair: pair[1] - pair[0]):
        group = list(group)
        yield group[0][1], group[-1][1]


def format_numbers_as_ranges(numbers, separator=", "):
    """[1,2,3,7] -> '1-3, 7'."""
    parts = []
    for first, last in numbers_to_ranges(numbers):
        parts.append(f"{first}" if first == last else f"{first}-{last}")
    return separator.join(parts)


def format_pagenames_as_ranges(pagenames, separator=", "):
    """
    Page names as ranges, with the ones that are not numbers listed first.

    A book's pages are not all numbered: roman front matter, plates, inserts.
    Anything that is not a plain integer cannot join a range, so it is sorted as
    a string and listed ahead of the numeric ranges rather than dropped.
    """
    numbers = [int(name) for name in pagenames if str(name).isdigit()]
    others = sorted(str(name) for name in pagenames if not str(name).isdigit())

    formatted = [
        separator.join(others),
        format_numbers_as_ranges(numbers, separator),
    ]
    return separator.join(part for part in formatted if part)
