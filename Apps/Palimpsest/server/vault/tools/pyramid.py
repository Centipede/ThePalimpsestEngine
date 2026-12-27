"""
The continuation-summary pyramid: planning the walk, and reporting on it.

A section's `EssentialDigest.llm_summary` is meant to be a compressed
representation of the book's semantic state at that point, for a model rather
than for a reader. Two steps make it one:

  * **down**, on the way into a section: write its representation knowing what
    the book has already established, broadest first. The call stops answering
    "what is this section about?" and starts answering "after this section, what
    do we now know, believe or have unresolved that matters for what comes next?"

  * **up**, on the way back out: once every subsection is done, synthesise the
    section's own representation together with its children's absorbed ones into
    one that stands for the entire subtree.

The second gives the recursion its invariant: **a section's absorbed
representation is sufficient to stand in for everything beneath it.** That is
what lets chapter 14.7.3 be written without dragging the whole book along.

The two steps interleave in one depth-first walk, down on entry and up on exit,
because a down step wants the *absorbed* representations of the subtrees before
it -- which do not exist until those subtrees have been walked. Two separate
passes over the tree cannot produce them.

**What is here is the arithmetic; the writing is not.** `PyramidWalk` answers
"what is the next step still needed?", `build_ascent_context` works out what a
section is written knowing, and `report()` turns the walk into the status the
maintenance screen draws. None of it makes a model call, which is why the status
endpoint works in this backend at all. The calls themselves --
`section_gather_essentials` for a down step and `section_absorb` for an up one --
live in `vault/tools/generating/`.

Nothing here keeps a cursor. The itinerary is rebuilt from the live tree every
time; the durable record of what is done is the digest row (`own_llm_summary`,
`absorbed_at`) and the processing manifest. That is deliberate -- the task
driving a walk is deleted the moment it finishes, and the section tree can change
underneath a run.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Literal, Optional

from django.db.models.functions import Collate, Length
from django.utils import timezone

from vault.models import EssentialDigest, LSContent, LSSection, SectionInfoRecord
from vault.models.pages import NATURAL
from vault.tools.essentials import ABSORBED, ESSENTIALS, section_label
from vault.tools.manifests import read_completed_batch

# How many times one step may fail before the walk gives up on it *for this run*.
# The step is then skipped so the rest of the subtree can still be done; the
# manifest flag stays unset, so a later run picks it up again. Without a cap a
# step that always raises would be retried on every tick for ever.
MAX_STEP_ATTEMPTS = 3


def own_representation(digest):
    """
    What this section's own text established, and nothing else.

    The fallback to `llm_summary` is for digests written before the pyramid
    existed: those have no `own_*` values, and their `llm_summary` describes the
    section alone, which is exactly what is wanted here. **But it is only safe
    while `absorbed_at` is unset.** Once a section has been absorbed its
    `llm_summary` covers the whole subtree -- including the very section the
    ascent is being assembled for -- and using it as the ancestor's "own text"
    would be circular.
    """
    if digest is None:
        return None
    if digest.own_llm_summary:
        return digest.own_llm_summary
    return None if digest.absorbed_at else digest.llm_summary


def subtree_representation(digest):
    """
    The best available representation of a section *and everything beneath it*.

    An absorbed `llm_summary` is the real thing. Short of that, the section's own
    representation is better than nothing and is the whole truth for a leaf -- it
    is simply incomplete for a section whose subsections are not absorbed yet.
    """
    if digest is None:
        return None
    if digest.absorbed_at:
        return digest.llm_summary
    return digest.own_llm_summary or digest.llm_summary


# ---------------------------------------------------------------------------
# The tree
# ---------------------------------------------------------------------------


@dataclass
class PyramidNode:
    section: LSSection
    depth: int
    has_text: bool
    parent: Optional["PyramidNode"] = None
    children: List["PyramidNode"] = field(default_factory=list)

    @property
    def pk(self):
        return self.section.pk

    @property
    def pf(self):
        return str(self.section.path_full)

    @property
    def label(self):
        return section_label(self.section)

    @property
    def is_vacuous(self):
        """
        No text of its own and no subsections -- a front-matter stub, a heading
        with nothing under it.

        It can never acquire a representation, so it is not a gap in its
        parent's absorb and must not hold the parent's 'absorbed' flag hostage
        for ever.
        """
        return not self.has_text and not self.children


class BookTree:
    """
    Every section of one book, in memory, as a tree.

    Two queries for the whole book, which is what keeps a walk from going N+1
    over `children()` / `ancestors()`.

    **The tree is built from `path`, the ltree column, not from `path_full`.**
    `path` is what `children()` and `descendants()` use, and the two are not
    always parallel -- see the module docstring of vault/models/structure.py.
    Sibling order is `subsections_ordered()`'s: the rows arrive globally sorted
    by the same two keys, and grouping a sorted sequence by parent preserves the
    order within each group.
    """

    def __init__(self, book):
        self.book = book
        rows = list(
            LSSection.objects.filter(of_book=book).order_by(
                "order_key", Collate("path_id", NATURAL)
            )
        )
        text_ids = set(
            LSContent.objects.filter(in_section__in=rows)
            .values_list("in_section_id", flat=True)
            .distinct()
        )

        self.nodes: Dict[int, PyramidNode] = {}
        self.roots: List[PyramidNode] = []
        by_path: Dict[str, PyramidNode] = {}

        for section in rows:
            labels = [str(label) for label in section.path]
            if not labels:
                # A pathless row is in nobody's tree. One exists in the wild,
                # and ltree would treat its empty path as an ancestor of
                # everything.
                continue
            node = PyramidNode(
                section=section, depth=len(labels), has_text=section.pk in text_ids
            )
            self.nodes[section.pk] = node
            by_path[str(section.path)] = node

        for path_str, node in by_path.items():
            labels = path_str.split(".")
            parent = by_path.get(".".join(labels[:-1])) if len(labels) > 1 else None
            if parent is None:
                self.roots.append(node)
            else:
                node.parent = parent
                parent.children.append(node)

    def node_for(self, section):
        return self.nodes.get(section.pk)

    def chain_to(self, node):
        """This node's proper ancestors, from the top of the book down to its parent."""
        chain = []
        current = node.parent
        while current is not None:
            chain.append(current)
            current = current.parent
        chain.reverse()
        return chain

    def subtree(self, node):
        """The node and its descendants, in reading order (depth-first, pre-order)."""
        out = [node]
        for child in node.children:
            out.extend(self.subtree(child))
        return out


@dataclass
class DigestState:
    """What is already done for one section."""

    exists: bool = False
    has_own: bool = False
    absorbed_at: Optional[datetime] = None
    modified_at: Optional[datetime] = None
    flags: List[str] = field(default_factory=list)


@dataclass
class PyramidStep:
    kind: Literal["down", "up"]
    node: PyramidNode

    @property
    def key(self):
        return f"{self.kind}:{self.node.pf}"

    def __str__(self):
        return self.key


class PyramidWalk:
    """
    One depth-first pass over a subtree, as a question that can be asked
    repeatedly: *what is the next step still needed?*

    **Deliberately stateless between ticks.** Rebuilding the itinerary from the
    live tree every time costs four queries and buys three things a stored list
    of steps cannot have:

      * it survives the task being deleted, which happens the moment a run
        finishes and also when a second run starts over an overlapping subtree;
      * it notices sections added, removed or moved while a walk is in progress;
      * **the prerequisite is implicit.** `next_step` returns the first *needed*
        step in depth-first entry/exit order, so a section's up step cannot be
        reached until every step inside its subtree is settled or abandoned.
        There is no second place where that condition is checked, and so no
        second place for it to be got wrong.

    It terminates for two independent reasons, which is deliberate. A step that
    runs writes the durable marker that makes its own `step_needed` false. And
    every run of a step is counted against MAX_STEP_ATTEMPTS whether it
    succeeded or not, so even a `step_needed` rule that was wrong about its own
    marker could only cost three calls.
    """

    def __init__(
        self, tree, root, run_started_at, force=False, needs=None, attempts=None
    ):
        self.tree = tree
        self.root = root
        self.run_started_at = run_started_at
        self.force = force
        self.attempts = dict(attempts or {})

        # 'digest' is not optional: the pyramid is built out of digests, and a
        # down step asked for nothing at all would return without doing anything
        # and be asked again for ever.
        asked = list(needs or ESSENTIALS)
        self.digest_needs = ["digest"] + [
            n for n in ESSENTIALS if n != "digest" and n in asked
        ]

        self.states: Dict[int, DigestState] = {}
        self._load_states()

    @classmethod
    def for_root(cls, section, run_started_at=None, force=False, needs=None, attempts=None):
        tree = BookTree(section.of_book)
        root = tree.node_for(section)
        if root is None:
            raise ValueError(f"Section {section.path_full} is not in its own book tree")
        return cls(
            tree,
            root,
            run_started_at or timezone.now(),
            force=force,
            needs=needs,
            attempts=attempts,
        )

    def _load_states(self):
        """
        Two queries: digest bookkeeping for the whole book, manifest flags for
        the subtree.

        The digest query **annotates the length** of `own_llm_summary` rather
        than selecting it. The walk only needs to know whether it is there, and
        these are the longest texts in the database -- pulling every section's
        for a decision that is a boolean would make the cheapest part of a tick
        the most expensive.
        """
        meta = (
            EssentialDigest.objects.filter(
                in_section__of_book=self.tree.book, in_block__isnull=True
            )
            .annotate(own_length=Length("own_llm_summary"))
            .values_list("in_section_id", "own_length", "absorbed_at", "modified_at")
        )

        for section_id, own_length, absorbed_at, modified_at in meta:
            self.states[section_id] = DigestState(
                exists=True,
                has_own=bool(own_length),
                absorbed_at=absorbed_at,
                modified_at=modified_at,
            )

        subtree_sections = [node.section for node in self.tree.subtree(self.root)]
        completed = read_completed_batch(SectionInfoRecord, subtree_sections)
        for section in subtree_sections:
            state = self.states.setdefault(section.pk, DigestState())
            state.flags = completed[section.pk]["essentials"]

    def state(self, node):
        return self.states.get(node.pk) or DigestState()

    def itinerary(self):
        """Every step the subtree could need, in the order it must be done."""
        steps = []

        def visit(node):
            if node.has_text:
                steps.append(PyramidStep("down", node))
            for child in node.children:
                visit(child)
            if node.children:
                steps.append(PyramidStep("up", node))

        visit(self.root)
        return steps

    def step_needed(self, step):
        if step.kind == "down":
            return self._down_needed(step.node)
        return self._up_needed(step.node)

    def _down_needed(self, node):
        if not node.has_text:
            return False
        state = self.state(node)

        if self.force:
            # "Needed" has to stop being true once the work is done, or a forced
            # run never ends. The comparison is against the start of THIS run,
            # so a step done by this run is finished while one done by an
            # earlier run is not.
            return (
                not state.exists
                or state.modified_at is None
                or state.modified_at < self.run_started_at
            )

        if not state.exists or not state.has_own:
            # No digest, or one written before the pyramid existed: it has no
            # own_* values and its llm_summary was made without any context to
            # continue from.
            return True
        return any(name not in state.flags for name in self.digest_needs)

    def _up_needed(self, node):
        if not node.children:
            # A leaf is its own subtree; its down step stamps absorbed_at.
            return False
        state = self.state(node)

        if state.absorbed_at is None:
            return True
        if state.absorbed_at >= self.run_started_at:
            # Already absorbed by this run. Not the same question as whether it
            # is *flagged*: an absorb that had to work around a missing child
            # writes the record and deliberately leaves the flag unset, so
            # asking about the flag here would schedule the same step again, and
            # again, for ever. The unset flag is what gets it repaired by a
            # later run, which is where the missing child might actually be.
            return False
        return self.force or ABSORBED not in state.flags

    def abandoned(self, step):
        return self.attempts.get(step.key, 0) >= MAX_STEP_ATTEMPTS

    def pending_steps(self):
        return [
            s for s in self.itinerary() if self.step_needed(s) and not self.abandoned(s)
        ]

    def next_step(self):
        for step in self.itinerary():
            if self.step_needed(step) and not self.abandoned(step):
                return step
        return None

    def note_attempt(self, step):
        """
        Count a run of this step, whatever comes of it.

        Counting attempts rather than failures is what makes the walk terminate
        for reasons that do not depend on every `step_needed` rule being right.
        """
        self.attempts[step.key] = self.attempts.get(step.key, 0) + 1
        return self.attempts[step.key]

    def report(self):
        """
        What is done and what is left -- the status endpoint's whole answer.

        `legacy` is the interesting column on a first run: a section that has a
        digest from before the pyramid and will therefore be written again.
        """
        nodes = self.tree.subtree(self.root)
        itinerary = self.itinerary()
        needed = [s for s in itinerary if self.step_needed(s)]
        next_step = self.next_step()
        sections = []

        for node in nodes:
            state = self.state(node)
            sections.append(
                {
                    "path_full": node.pf,
                    "label": node.label,
                    "depth": node.depth,
                    "has_text": node.has_text,
                    "children": len(node.children),
                    "vacuous": node.is_vacuous,
                    "digest": state.exists,
                    "own_done": state.has_own,
                    "legacy": state.exists and not state.has_own and node.has_text,
                    "absorbed_done": state.absorbed_at is not None
                    and ABSORBED in state.flags,
                    "absorbed_at": state.absorbed_at,
                    "flags": state.flags,
                    "attempts": self.attempts.get(f"down:{node.pf}", 0)
                    + self.attempts.get(f"up:{node.pf}", 0),
                }
            )

        return {
            "root": self.root.pf,
            "book": self.tree.book.machine_name,
            "force": self.force,
            "needs": self.digest_needs,
            "totals": {
                "sections": len(nodes),
                "with_text": sum(1 for n in nodes if n.has_text),
                "vacuous": sum(1 for n in nodes if n.is_vacuous),
                "own_done": sum(1 for s in sections if s["own_done"]),
                "absorbed_done": sum(1 for s in sections if s["absorbed_done"]),
                "steps_total": len(itinerary),
                "steps_remaining": len(needed),
                "steps_abandoned": sum(1 for s in itinerary if self.abandoned(s)),
            },
            "next_step": str(next_step) if next_step else None,
            "sections": sections,
        }


def digests_by_section(pks):
    """{section_id: EssentialDigest} for the sections named, in one query."""
    pks = list(pks)
    if not pks:
        return {}
    rows = EssentialDigest.objects.filter(in_section_id__in=pks, in_block__isnull=True)
    return {row.in_section_id: row for row in rows}


# ---------------------------------------------------------------------------
# The ascent: what a section is written knowing
# ---------------------------------------------------------------------------

#: Per-level character budgets. The broad levels summarise whole parts of the
#: book and would otherwise crowd out the section actually being written about;
#: the level just above the target matters most, so it is the most generous.
ASCENT_BUDGET_BROAD = 1800
ASCENT_BUDGET_LOCAL = 5000
ASCENT_BUDGET_OWN = 6000

#: Preceding siblings kept per level, the nearest ones.
ASCENT_MAX_SIBLINGS = 8


def clip(text, limit):
    """
    Cut to a budget, **visibly**. A model told that something was cut will not
    treat the fragment as the whole of what that part of the book established.
    """
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + " […truncated]"


@dataclass
class AscentLevel:
    """One level of the pyramid: an ancestor's own text, and what precedes the
    way down to the section being written."""

    depth: int
    ancestor: PyramidNode
    toward: PyramidNode
    own_text: Optional[str]
    preceding: List[tuple]
    omitted: int = 0

    @property
    def is_empty(self):
        return not self.own_text and not any(text for _node, text in self.preceding)


def build_ascent_context(tree, node):
    """
    The pyramid for one section: broad to local, one level per ancestor.

    For each proper ancestor two things are collected: what that ancestor's own
    text established, and the absorbed representations of its children that come
    *before* the way down to the section. The last level is therefore the
    section's own parent and its preceding siblings, which is the most local
    context there is.

    **What is deliberately not here**: anything that comes after the section, and
    an ancestor's own absorbed representation -- which stands for a subtree
    containing the section itself, and would hand the section a summary of its
    own text before it has been written.
    """
    chain = tree.chain_to(node)
    wanted, plans = set(), []

    for index, ancestor in enumerate(chain):
        toward = chain[index + 1] if index + 1 < len(chain) else node
        siblings = ancestor.children
        try:
            cut = next(
                i for i, child in enumerate(siblings) if child.pk == toward.pk
            )
        except StopIteration:
            # The way down is not among the children it was reached through: the
            # tree changed under us, or path and path_full disagree. Take nothing
            # rather than guess.
            cut = 0
        preceding = siblings[:cut]
        omitted = max(0, len(preceding) - ASCENT_MAX_SIBLINGS)
        if omitted:
            preceding = preceding[-ASCENT_MAX_SIBLINGS:]

        plans.append((ancestor, toward, preceding, omitted))
        wanted.add(ancestor.pk)
        wanted.update(sibling.pk for sibling in preceding)

    digests = digests_by_section(wanted)

    return [
        AscentLevel(
            depth=index + 1,
            ancestor=ancestor,
            toward=toward,
            own_text=own_representation(digests.get(ancestor.pk)),
            preceding=[
                (sibling, subtree_representation(digests.get(sibling.pk)))
                for sibling in preceding
            ],
            omitted=omitted,
        )
        for index, (ancestor, toward, preceding, omitted) in enumerate(plans)
    ]


def _level_heading(level, book):
    """At the top of the tree the ancestor is the book's own root section, so
    name the book instead."""
    if level.ancestor.parent is None:
        return f'the book "{book.title}"'
    return f'"{level.ancestor.label}"'


def _render_level(level, book, budget):
    lines = []
    where = _level_heading(level, book)

    if level.own_text:
        lines.append(f"## Own text of {where}")
        lines.append(clip(level.own_text, ASCENT_BUDGET_OWN))
        lines.append("")

    if level.preceding:
        lines.append(
            f'## Parts of {where} preceding "{level.toward.label}" '
            "(each stands for its whole subtree)"
        )
        if level.omitted:
            lines.append(f"... [{level.omitted} earlier part(s) omitted] ...")
        for sibling, text in level.preceding:
            if text:
                lines.append(f"[{sibling.label}]")
                lines.append(clip(text, budget))
            else:
                lines.append(f"[{sibling.label} - no representation available]")
            lines.append("")

    return lines


def render_ascent_context(levels, book):
    """
    Lay the levels out broadest first, with the section's own parent under its
    own heading.

    The headings are in English although the representations themselves are in
    the book's language: they are scaffolding for the model, like the field
    names of a schema, and the prompt is explicit that every field it writes
    stays in the language of the source.
    """
    levels = [level for level in levels if not level.is_empty]
    if not levels:
        return ""

    broad, local = levels[:-1], levels[-1]
    out = []

    if broad:
        out.append("=== BOOK CONTEXT (broad to local) ===")
        out.append("")
        for level in broad:
            out.extend(_render_level(level, book, ASCENT_BUDGET_BROAD))

    out.append("=== LOCAL CONTEXT ===")
    out.append("")
    out.extend(_render_level(local, book, ASCENT_BUDGET_LOCAL))

    return "\n".join(out).rstrip()
