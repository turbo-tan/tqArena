"""Improvement jobs: an agent proposes one change per round on its own branch; the runner (never the agent) runs the
job's checks and score on a clean copy of the candidate and keeps it only if it beats the best so far."""
