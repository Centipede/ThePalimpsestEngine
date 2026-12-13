"""
Locating a quote in the paragraph it was copied from.

Pulled out on its own, away from the module that generates findings, so that
`curation.py` can use it without importing an LLM module. It is the only thing
the curation tools needed from over there.
"""

from fuzzysearch import find_near_matches

# Only the leading window of a quote is searched for. A long quote costs
# quadratically more to match, and the opening words are enough to find the
# passage -- the tail is then taken on length.
QUOTE_WINDOW = 120


def locate_quote(quote, block_text):
    """
    Where a quote sits in its block, as `(start, end)` offsets, or None.

    Fuzzy on purpose, because the quote was copied by a language model and the
    small edits one makes while copying are all benign: collapsed whitespace, an
    em dash for a hyphen, a dropped diacritic, an elided tail. The edit distance
    allowed scales with the length of the window searched, floored at 2 and
    capped at 8.

    **None means the quote is not in this block at all**, which is worth acting
    on: the finding is either invented or filed against the wrong block. The
    curation tools treat it as the latter and go looking.

    The offsets are worth keeping rather than recomputing: with them the reader
    highlights the passage directly instead of searching the paragraph again.
    """
    quote = (quote or "").strip()
    if not quote or not block_text:
        return None

    part = quote[:QUOTE_WINDOW]
    max_l_dist = max(2, min(8, len(part) // 10))

    matches = find_near_matches(part, block_text, max_l_dist=max_l_dist)
    if not matches:
        return None

    match = min(matches, key=lambda m: m.dist)
    start = match.start
    if len(quote) > len(part):
        # Only the leading window was searched for: extend to the length quoted.
        end = min(len(block_text), start + len(quote))
    else:
        end = match.end

    return start, end
