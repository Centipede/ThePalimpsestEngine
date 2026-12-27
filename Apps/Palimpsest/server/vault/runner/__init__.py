"""
What the library gives the runner to do.

`service/runner/` is the host: a loop, a lock, a heartbeat and four watchdogs
that know nothing about jobs. This package is the tenant side -- two slice
sources, each with its own notion of what a subject is, what counts as progress
on it, and what giving up on it means.

    PALIMPSEST_RUNNER_SOURCES=vault.runner.gather.source,vault.runner.matching.source

Highest priority first, which is the order above and the default in
`service/runner/config.py`. The ordering is load-bearing: see "Priority, and the
yielding that Beat gave for free" in §14.

**The two subjects are not the same kind of thing, and that is the reason the
loop's interface is shaped the way it is.** A gather-info subject is a *job* --
one section, one phase, its own cursor. A match-identity subject is a *task*: its
triage batch deliberately spans several of its jobs, filling one call from as many
sections as it takes, because the dossier travels once and the questions are
cheap. So a scan's progress, and a scan's abandonment, belong to the task, and
`BackgroundJob.stopped_reason` could not express either even if it were set.
"""
