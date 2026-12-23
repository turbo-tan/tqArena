# /crew workers on other machines (agentd)

By default a /crew worker answers as text in the room thread. With a **runner**, each worker's tasks run as a coding task on a machine of your
choice, in their own git worktree, driven by an OpenAI-compatible engine (tqserve). The worker's reply is then the real diff and test output, and the
reviewers judge that.

## On the machine that runs the work

```bash
export TQ_AGENTD_TOKEN=<16+ random characters>           # clients send it as a Bearer token
export TQ_AGENTD_REPOS=/home/me/code/myrepo:/home/me/code/other   # repos a task may use (colon separated)
python -m tq_arena.agentd --port 8790                     # listens on 127.0.0.1; reach it over SSH or Tailscale
```

Tasks live in `~/work/agentd/<id>` (worktree on branch `crew/<id>`). The repo's own checkout is never touched; delete a worktree with
`git worktree remove` and its branch when you are done. A task has four tools (list_dir, read_file, write_file, run), limited to its folder, a 60 s
limit per command, no secrets in the command environment, and step and time limits.

From your machine: `ssh -L 8790:127.0.0.1:8790 that-machine`.

## In the room

```
/crew role @planner orchestrator
/crew role @dev1 worker
/crew role @dev2 worker
/crew role @checker reviewer Run the tests before approving
/crew runner http://127.0.0.1:8790 /home/me/code/myrepo main http://engine.example.test:8080/v1 tqllm max_steps=30 max_seconds=900
/crew roles
/crew add a --version flag to the CLI and a test for it
/crew go            # after the plan is shown
```

Set `TQ_AGENTD_TOKEN` (the same value) in the environment of the tqArena process. `/crew runner off` returns to text workers.

## Limits to know

- One runner per room; each worker gets its own task and worktree on it.
- Commands in a task can reach the network (no namespace isolation yet): use a machine and repo you are comfortable with.
- Nothing merges the `crew/<id>` branches; the orchestrator sees the diffs and you merge what you want.
- agentd does not claim machine slots; claim the machine first if the engine it talks to needs a GPU.
