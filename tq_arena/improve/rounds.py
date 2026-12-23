"""One round of an improvement job, resumable from the job folder's state (state.json + attempts.jsonl).

Exit codes (for the slots board's round_runner.sh): 0 = round done, more to do; 10 = job finished (budget or stall).
Checks and score run on `git archive` of the candidate commit, never in the agent's checkout, inside the job's
container (no network) unless the settings allow the host explicitly."""
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import statistics
import subprocess
import tempfile
import time

from . import agent as agent_mod

MORE, FINISHED = 0, 10


def sh(cmd, cwd, timeout=None, env=None):
    p = subprocess.run(cmd, cwd=cwd, shell=isinstance(cmd, str), capture_output=True, text=True, timeout=timeout,
                       env=env)
    return p.returncode, (p.stdout + p.stderr)


def git(repo, *args):
    rc, out = sh(["git", "-C", str(repo), *args], None)
    if rc:
        raise RuntimeError(f"git {' '.join(args)}: {out.strip()[:400]}")
    return out.strip()


class Round:
    def __init__(self, job, propose=None):
        self.job = job
        self.dir = job.folder
        self.checkout = self.dir / "checkout"
        self.state_path = self.dir / "state.json"
        self.attempts_path = self.dir / "attempts.jsonl"
        self.trace = []
        self.propose = propose or (lambda checkout, context: agent_mod.propose(job.agent, job, checkout, context,
                                                                               trace=self.trace))

    # ---- state ----
    def state(self):
        return json.loads(self.state_path.read_text()) if self.state_path.exists() else {}

    def save(self, st):
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(st, indent=1))
        os.replace(tmp, self.state_path)

    def attempts(self):
        if not self.attempts_path.exists():
            return []
        return [json.loads(l) for l in self.attempts_path.read_text().splitlines() if l.strip()]

    def record(self, row):
        with self.attempts_path.open("a") as f:
            f.write(json.dumps(row) + "\n")

    # ---- evaluation (runner only) ----
    def _exec(self, cmd, src):
        timeout = self.job.timeout_min * 60
        if self.job.container:
            docker = ["docker", "run", "--rm", "--network", "none", "--pull=never", *self.job.container_args,
                      "-v", f"{src}:/work", "-w", "/work", self.job.container, "sh", "-c", cmd]
            return sh(docker, None, timeout)
        if not self.job.allow_host:
            raise RuntimeError("no run.container set and run.allow_host is false: refusing to run candidate code")
        return sh(cmd, src, timeout)

    def evaluate(self, commit, runs=1):
        """Checks, then the score `runs` times, on a clean export of `commit`."""
        src = Path(tempfile.mkdtemp(prefix="eval-", dir=self.dir))
        try:
            rc, out = sh(f"git -C {shlex.quote(str(self.checkout))} archive {commit} | tar x -C {shlex.quote(str(src))}", None)
            if rc:
                return {"ok": False, "error": "export failed: " + out[-400:]}
            for c in self.job.checks:
                rc, out = self._exec(c, src)
                if rc:
                    return {"ok": False, "error": f"check failed: {c}", "log": out[-2000:]}
            scores = []
            for _ in range(runs):
                rc, out = self._exec(self.job.score_cmd, src)
                m = re.search(self.job.score_pattern, out.strip())
                if rc or not m:
                    return {"ok": False, "error": f"score failed rc={rc}", "log": out[-2000:]}
                scores.append(float(m.group(1)))
            return {"ok": True, "score": statistics.median(scores), "scores": scores, "log": out[-1000:]}
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": f"timeout after {self.job.timeout_min} min"}
        finally:
            shutil.rmtree(src, ignore_errors=True)

    # ---- the round ----
    def _prepare(self):
        if not (self.checkout / ".git").exists():
            git(self.dir, "clone", "-q", self.job.repo, str(self.checkout))
        else:
            sh(["git", "-C", str(self.checkout), "fetch", "-q", "origin"], None)

    def _context(self, st):
        rows = self.attempts()[-12:]
        table = "\n".join(f"round {a['round']}: {a['verdict']}" + (f", score {a['score']:.6g}" if a.get("score") is not None else "")
                          + f" | {a.get('summary', '')[:300]}" for a in rows) or "(none yet)"
        last = rows[-1] if rows else {}
        tail = f"\nLast check/score output (round {last['round']}):\n{last['log'][-1500:]}" if last.get("log") else ""
        label = f" ({self.job.score_label})" if self.job.score_label else ""
        return (f"Score{label}: {self.job.direction} is better. Baseline {st['baseline']:.6g}, best so far "
                f"{st['best']['score']:.6g} (round {st['best']['round']}). A change must beat the best by more than "
                f"{self.job.margin:.1%}.\nProtected paths: {', '.join(self.job.protected) or '(none)'}\n\n"
                f"Attempts so far:\n{table}{tail}")

    def run(self):
        st = self.state()
        self._prepare()
        if not st:  # first round: measure the base (noise_runs times) as the baseline
            base = git(self.checkout, "rev-parse", self.job.base if self.job.base != "HEAD" else "HEAD")
            ev = self.evaluate(base, max(1, self.job.noise_runs))
            if not ev["ok"]:
                raise RuntimeError(f"baseline does not pass: {ev['error']}\n{ev.get('log', '')[-800:]}")
            st = {"job": self.job.name, "started": time.time(), "baseline": ev["score"], "baseline_runs": ev["scores"],
                  "best": {"round": 0, "commit": base, "score": ev["score"]}, "round": 0, "since_gain": 0}
            self.save(st)
        if st["round"] >= self.job.rounds or st["since_gain"] >= self.job.stall:
            return FINISHED
        n = st["round"] + 1
        branch = f"{self.job.branch_prefix}{n}"
        git(self.checkout, "checkout", "-q", "-f", "-B", branch, st["best"]["commit"])
        git(self.checkout, "clean", "-qfdx")
        summary = self.propose(self.checkout, self._context(st))
        row = {"round": n, "at": time.time(), "branch": branch, "summary": summary, "score": None,
               "trace": self.trace[-60:]}
        changed = sorted(set(git(self.checkout, "diff", "--name-only", "HEAD").splitlines())
                         | set(git(self.checkout, "ls-files", "--others", "--exclude-standard").splitlines()))
        bad = [c for c in changed if any(c == p.rstrip("/") or c.startswith(p.rstrip("/") + "/") for p in self.job.protected)]
        if not changed:
            row["verdict"] = "no change"
        elif bad:
            row["verdict"] = "rejected: touched protected " + ", ".join(bad[:5])
        else:
            git(self.checkout, "add", "-A")
            sh(["git", "-C", str(self.checkout), "-c", "user.name=improve-" + self.job.name, "-c",
                "user.email=improve@localhost", "commit", "-qm", f"{self.job.name} round {n}: {summary[:200]}"], None)
            commit = git(self.checkout, "rev-parse", "HEAD")
            row.update(commit=commit, files=changed[:50])
            ev = self.evaluate(commit)
            row["log"] = ev.get("log", "")
            if not ev["ok"]:
                row["verdict"] = ev["error"]
            else:
                row["score"] = ev["score"]
                if self.job.better(ev["score"], st["best"]["score"]):
                    row["verdict"] = "KEPT"
                    st["best"] = {"round": n, "commit": commit, "score": ev["score"]}
                else:
                    row["verdict"] = f"not better than {st['best']['score']:.6g}"
        st["round"] = n
        st["since_gain"] = 0 if row["verdict"] == "KEPT" else st["since_gain"] + 1
        self.record(row)
        self.save(st)
        return FINISHED if (n >= self.job.rounds or st["since_gain"] >= self.job.stall) else MORE
