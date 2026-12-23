# 1. Compare two answers

Goal: compare a concrete coding answer while keeping the request conditions clear.

1. Press **Compare** and choose **Compare with another model**. Choose a model in each
   window. The other settings below need **Settings > Chat > Expert controls**.
2. Set the same maximum output budget (512) and disable tools. Use the same
   reasoning setting where both engines support it; otherwise record the difference.
3. Send this one prompt to both windows:

```text
Write a Python function merge_intervals(intervals) for integer, half-open
[start, end) intervals. Merge overlapping intervals but keep touching intervals
separate. Ignore empty intervals and reject reversed intervals. Return sorted
intervals without mutating the input. Include three tests covering touching,
nesting and an empty input. Explain the boundary decision in two sentences.
```

Check correctness before speed: `[1,3)` and `[3,5)` must remain separate.
Read the finished-run metrics and their source. Engine timing and a client wall
clock estimate measure different things. A longer answer is not a fair speed win.

Next: change only the system prompt in one window to "Be concise and prioritise
edge cases", then rerun. Save each configuration as a named profile. Start a new
session to check that you understand which settings persist and which conversation
context you carried across.
