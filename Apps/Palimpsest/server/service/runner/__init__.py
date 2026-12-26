"""
The background runner: a polling loop in a container of its own.

See Documentation/Planning/BackendMigration.md section 14 for the design and the
reasoning. In short: the job table has always been the queue, nothing has ever
dispatched, so there is no broker here and no scheduler -- only a loop that takes
one bounded slice at a time and sleeps when there is nothing to take.

**Why this lives in `service` and not in `vault`.** The runner is the host, not a
tenant. `vault` may not import `study`, so a runner owned by `vault` could never
run a study slice without breaking the one-way arrow; a runner owned by `service`
imports neither, and asks for its slice sources by dotted path out of settings
(`PALIMPSEST_RUNNER_SOURCES`). Nothing in this package knows what a job is.

The parts, smallest first:

  * `config`     -- the environment knobs, read once, validated against each other
  * `heartbeat`  -- a timestamp in a file, which is the only state with no table
  * `lock`       -- `pg_try_advisory_lock`, re-asserted every tick
  * `budget`     -- the model-call ceiling, the only guard aimed at money
  * `sources`    -- what a slice source and a subject have to be
  * `loop`       -- the loop and its four watchdogs
"""
