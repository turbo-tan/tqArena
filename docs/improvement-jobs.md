# Improvement jobs (self-improving loops)

An agent proposes one change per round on its own branch; the runner, never the agent, runs the job's checks and
score on a clean `git archive` of the candidate and keeps it only if every check passes and the score beats the best
so far by more than the job's margin. Code:
`tq_arena/improve/` (`job.py` files, `agent.py` the proposing agent, `rounds.py` one resumable round, `cli.py`).

## Deploy (a separate folder per machine, nothing in the repository)

    mkdir -p ~/deploy/tqarena-improve/jobs/<name>
    cp deploy/improve/settings.example.toml ~/deploy/tqarena-improve/settings.toml        # edit: brain, container
    cp deploy/improve/jobs/example/job.toml ~/deploy/tqarena-improve/jobs/<name>/job.toml # edit: target, score, checks
    tq-arena-improve round  ~/deploy/tqarena-improve/jobs/<name>    # one round: exit 0 more, 10 finished, 1 error
    tq-arena-improve status ~/deploy/tqarena-improve/jobs/<name>

On a shared fleet run the rounds on a machine slot so queued work goes first:

    SLOT_HOLDER=improve-<name> round_runner.sh <machine> gpu "improve <name>" 60 40 -- \
        tq-arena-improve round ~/deploy/tqarena-improve/jobs/<name>

## Rules built in
- No secrets in files: a key in settings or a job (`api_key`, `token`, `password`, `secret`) is refused; name the
  environment variable instead (`api_key_env`).
- The agent has file tools only (list, read, search, replace, write) inside the job checkout; `.git` and the job's
  `protected` paths are off limits, and a candidate touching a protected path is rejected without being run.
- Candidate code runs only in `run.container` (no network) unless the settings say `allow_host = true`.
- Every attempt is a row in `attempts.jsonl` (round, branch, commit, files, summary, verdict, score, log tail); the
  baseline is the median of `noise_runs` runs of the untouched base.
- Nothing is merged or pushed: winners are branches in the job checkout for a person to review.

## Settings for the app
- `TQ_ARENA_ROUTER` (for example `http://<host>:18900/v1`): an llm-router that chooses local models; workers may call
  it only with its routing names (`auto`, `auto-local`). Unset: no router is trusted. (Replaces an address that was
  written into the code.)
