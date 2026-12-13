"""
The essentials vocabulary, and standing down a stale 'absorbed' claim.

Twenty lines of pure database work that were stranded in a 334-line module full
of LLM calls. The generation half -- writing a digest, writing an outline --
stayed behind; what is here is the part that decides what is no longer true.
"""

from vault.models import EssentialDigest, SectionInfoRecord
from vault.tools.manifests import remove_from_manifest_batch

# What one gather-essentials call produces.
ESSENTIALS = ["digest", "outline"]
# The flag the pyramid's up step sets, once a section's digest stands for its
# whole subtree rather than for the section alone.
ABSORBED = "absorbed"
# The whole section-level vocabulary: what the API reports and what removal
# accepts.
SECTION_ESSENTIALS = ESSENTIALS + [ABSORBED]


def section_digest(section):
    """The section's own digest, as opposed to the digests of its content blocks."""
    return EssentialDigest.objects.filter(
        in_section=section, in_block__isnull=True
    ).first()


def has_own_representation(section):
    """
    Whether this section's digest was written by a step that knew about the
    pyramid.

    A digest made before the pyramid existed has no `own_*` values, and its
    `llm_summary` was written with no context beyond the section's own
    paragraphs. The manifest cannot tell you that -- it says 'digest', and it is
    not wrong -- so **the absence of `own_llm_summary` is the marker**, and it is
    what lets a re-run find the old digests without being forced.
    """
    digest = section_digest(section)
    return digest is not None and bool(digest.own_llm_summary)


def invalidate_absorbed_ancestors(section, operation="gather-essentials"):
    """
    Stand down the 'absorbed' claim of every ancestor of a section whose digest
    just changed.

    An absorbed representation stands for a whole subtree, so rewriting anything
    inside that subtree makes it a lie. Clearing the flag and the stamp is what
    makes a later run rebuild upward instead of leaving a stale summary in place
    for ever.

    It deliberately reaches **above the root of whatever run is in progress**:
    those ancestors are now genuinely un-absorbed, whether or not this run
    intends to get to them.
    """
    ancestors = list(section.ancestors().exclude(pk=section.pk))
    if not ancestors:
        return

    EssentialDigest.objects.filter(
        in_section__in=ancestors, in_block__isnull=True
    ).update(absorbed_at=None)
    remove_from_manifest_batch(
        SectionInfoRecord, ancestors, essentials=[ABSORBED], operation=operation
    )


def section_label(section):
    """
    A short identifier for a section: "6.4.3 The impeachment".

    Not `path_full`. This is what tells a reader -- or a model -- where it is in
    the book, and the author's own numbering plus the chapter title is what
    carries that. Falls back to `path_id` for the sections that have neither.
    """
    bits = [(section.number_code or section.path_id or "").strip()]
    title = (section.pure_title or section.title_text or "").strip()
    if title:
        bits.append(title)
    return " ".join(bit for bit in bits if bit)
