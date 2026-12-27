"""
What a gather run clears away, and what it makes of a clustering answer.

Two pure halves of the facet pipeline -- clearing away, and working out what a
clustering answer means -- with no model call, no prompt, and the same answer every
time. `generating/findings.py` is what then asks, and `curation.py` is what a
person does by hand afterwards.

**One rule governs this file.** By the manifest's own convention a flag that is
absent means nothing about that work is trusted -- so the findings sitting on an
unflagged block are the debris of a half-finished run, and a re-run is free to
delete them. The exception is anything a person made: an occurrence created
through the curation API is not debris, and destroying curated work silently is
the one failure here nobody would forgive.
"""

import logging

from vault.models import FindingContext, FindingOccurrence

logger = logging.getLogger(__name__)


def discard_block_leftovers(section, blocks, facet):
    """
    Delete this facet's block-level findings on these blocks, and any context
    left holding nothing as a result. Returns how many occurrences went.

    Called before regenerating blocks whose facet flag is not set. Without it,
    writing fresh occurrences would stack a second copy on top of the debris.

    **A context emptied this way is deleted, and that loses nothing.**
    `FindingOccurrence.of_context` is SET_NULL, so occurrences on *other* blocks
    that shared the context survive and go back to `of_context = NULL` -- which
    is exactly what the clustering phase looks for. They become re-clusterable
    rather than lost.

    **Hand-made findings are exempt**, and the exemption is written as two
    queries rather than one `.exclude(extracted_data__manual=True)`. Excluding on
    a JSON key is not NULL-safe: a row whose `extracted_data` is NULL or simply
    lacks the key makes the comparison NULL, and `NOT NULL` is NULL rather than
    true, so such a row falls out of the queryset and is never deleted. An
    `exclude()` over a list of integers has no such hole. This is the same trap
    that once left the runner idling beside a queued scan -- see §14.
    """
    candidates = FindingOccurrence.objects.filter(
        in_section=section, of_facet=facet, in_block__in=blocks
    )
    curated = list(
        candidates.filter(extracted_data__manual=True).values_list("pk", flat=True)
    )

    deleted, _ = candidates.exclude(pk__in=curated).delete()
    if not deleted:
        return 0

    emptied, _ = FindingContext.objects.filter(
        in_section=section, of_facet=facet, occurrences__isnull=True
    ).delete()
    if emptied:
        logger.info(
            "findings: removed %s empty context(s) for facet %s in section %s.",
            emptied,
            facet.machine_name_plural,
            section.path_full,
        )
    if curated:
        logger.info(
            "findings: kept %s hand-made occurrence(s) in section %s.",
            len(curated),
            section.path_full,
        )
    return deleted


def resolve_clusters(clusters, by_mention_id):
    """
    Map the clusters a model returned onto occurrences, touching no database.

    Resolving before writing is what keeps a cluster that turns out to be empty
    from leaving a context behind with nothing in it -- the API serialises such a
    context as a real entity holding no mentions, and a reader who opens it finds
    a chip that goes nowhere.

    Returns `(resolved, unknown_ids, duplicate_ids, empty_clusters, unclustered)`:

      resolved        `[(name, [occurrence, ...]), ...]`, only the clusters that
                      hold at least one occurrence
      unknown_ids     ids the answer named that were never in the list it was given
      duplicate_ids   ids claimed by more than one cluster; the first keeps them
      empty_clusters  names of clusters that resolved to nothing
      unclustered     ids the answer left out altogether

    The four lists of trouble are returned rather than raised, because none of
    them spoils the clusters that did resolve: they are recorded in the manifest
    as processing errors and the good work still lands.
    """
    resolved, unknown_ids, duplicate_ids, empty_clusters = [], [], [], []
    claimed = set()

    for cluster in clusters:
        if not isinstance(cluster, dict):
            continue
        found = []
        for mention_id in cluster.get("mention_ids") or []:
            # str(): the schema asks for strings, but a model that answers with a
            # bare number should be reported as an unknown id rather than crash
            # the phase.
            key = ("" if mention_id is None else str(mention_id)).strip()
            if key not in by_mention_id:
                unknown_ids.append(mention_id)
                continue
            if key in claimed:
                # An occurrence belongs to one entity. The first cluster to claim
                # it wins, so a later singleton cannot quietly steal a mention
                # out of an already assembled cluster.
                duplicate_ids.append(key)
                continue
            claimed.add(key)
            found.append(by_mention_id[key])

        name = (cluster.get("name") or "").strip()
        if found:
            resolved.append((name, found))
        else:
            empty_clusters.append(name)

    unclustered = [key for key in by_mention_id if key not in claimed]
    return resolved, unknown_ids, duplicate_ids, empty_clusters, unclustered
