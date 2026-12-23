"""Job and settings files. Both live in a deploy folder outside any repository; neither may hold a secret: an agent
API key is named by the environment variable that holds it (`api_key_env`), never written down."""
from dataclasses import dataclass, field
from pathlib import Path
import re
import tomllib

SECRET_KEYS = re.compile(r"(^|_)(api_key|token|password|secret)$")


def _no_secrets(table, where):
    for key, value in table.items():
        if isinstance(value, dict):
            _no_secrets(value, f"{where}.{key}")
        elif SECRET_KEYS.search(key) and value:
            raise ValueError(f"{where}.{key}: secrets do not go in files; set api_key_env to an environment variable name")


@dataclass
class Agent:
    base_url: str
    model: str
    api_key_env: str = ""
    max_steps: int = 30
    max_tokens: int = 4096
    temperature: float = 0.6


@dataclass
class Job:
    name: str
    repo: str
    base: str
    branch_prefix: str
    instructions: str
    score_cmd: str
    direction: str = "lower"
    score_pattern: str = r"(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*$"
    score_label: str = ""
    noise_runs: int = 3
    margin: float = 0.005
    checks: list = field(default_factory=list)
    protected: list = field(default_factory=list)
    container: str = ""
    container_args: list = field(default_factory=list)
    allow_host: bool = False
    timeout_min: int = 30
    rounds: int = 40
    stall: int = 10
    agent: Agent = None
    notify: dict = field(default_factory=dict)
    folder: Path = None

    def better(self, score, best):
        gain = (best - score) if self.direction == "lower" else (score - best)
        return gain > abs(best) * self.margin


def load(job_dir, settings_path=None):
    """job_dir/job.toml, with defaults (agent endpoint, container) from settings.toml."""
    job_dir = Path(job_dir).resolve()
    settings = {}
    if settings_path and Path(settings_path).exists():
        settings = tomllib.loads(Path(settings_path).read_text())
        _no_secrets(settings, "settings")
    raw = tomllib.loads((job_dir / "job.toml").read_text())
    _no_secrets(raw, "job")
    target, score, run = raw.get("target", {}), raw.get("score", {}), raw.get("run", {})
    agent = {**settings.get("agent", {}), **raw.get("agent", {})}
    run = {**settings.get("run", {}), **run}
    direction = score.get("direction", "lower")
    if direction not in ("lower", "higher"):
        raise ValueError("score.direction is lower or higher")
    if not score.get("cmd") or not target.get("repo") or not target.get("branch_prefix"):
        raise ValueError("job needs target.repo, target.branch_prefix and score.cmd")
    budget = raw.get("budget", {})
    return Job(
        name=raw.get("name") or job_dir.name, repo=target["repo"], base=target.get("base", "HEAD"),
        branch_prefix=target["branch_prefix"], instructions=raw.get("instructions", "").strip(),
        score_cmd=score["cmd"], direction=direction, score_pattern=score.get("pattern", Job.score_pattern),
        score_label=score.get("label", ""), noise_runs=int(score.get("noise_runs", 3)),
        margin=float(score.get("margin", 0.005)), checks=list(raw.get("checks", {}).get("cmds", [])),
        protected=list(target.get("protected", [])), container=run.get("container", ""),
        container_args=list(run.get("container_args", [])), allow_host=bool(run.get("allow_host", False)),
        timeout_min=int(run.get("timeout_min", 30)), rounds=int(budget.get("rounds", 40)),
        stall=int(budget.get("stall", 10)), agent=Agent(**agent) if agent else None,
        notify={**settings.get("notify", {}), **raw.get("notify", {})}, folder=job_dir)
