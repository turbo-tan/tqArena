"""tq-arena-improve: run one round of an improvement job, or show its status.

  tq-arena-improve round  <job dir> [--settings settings.toml]   exit 0 more to do, 10 finished, 1 error
  tq-arena-improve status <job dir>

Run it in rounds on a machine slot with the slots board's round_runner.sh, which gives way to queued work between rounds:
  SLOT_HOLDER=improve-<job> round_runner.sh <machine> gpu "improve <job>" 60 40 -- tq-arena-improve round <job dir> --settings ..."""
import argparse
import json
from pathlib import Path
import sys

from . import job as job_mod, notify
from .rounds import Round


def main(argv=None):
    ap = argparse.ArgumentParser(prog="tq-arena-improve")
    ap.add_argument("cmd", choices=["round", "status"])
    ap.add_argument("job_dir")
    ap.add_argument("--settings", default=None)
    a = ap.parse_args(argv)
    settings = a.settings or (Path(a.job_dir).resolve().parent.parent / "settings.toml")
    job = job_mod.load(a.job_dir, settings)
    r = Round(job)
    if a.cmd == "status":
        st = r.state()
        rows = r.attempts()
        print(json.dumps({"job": job.name, "baseline": st.get("baseline"), "best": st.get("best"),
                          "rounds": st.get("round", 0), "since_gain": st.get("since_gain", 0),
                          "kept": sum(x["verdict"] == "KEPT" for x in rows)}, indent=1))
        return 0
    try:
        before = r.state().get("round", 0)
        rc = r.run()
        st = r.state()
        # notices only for a round run now: an already-finished job called again stays quiet
        text = notify.round_text(job, rc, r.attempts()[-1], st) if st.get("round", 0) > before else None
    except Exception as e:
        print(f"tq-arena-improve: {e}", file=sys.stderr)
        rc, text = 1, notify.round_text(job, 1, str(e)[:300], {})
    if text:
        notify.telegram(text, job.notify)
    return rc


if __name__ == "__main__":
    sys.exit(main())
