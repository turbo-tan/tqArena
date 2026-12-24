#!/usr/bin/env python3
"""machine-info: a read-only MCP server (stdio) so an Arena model can see the fleet's hardware and pick a tqLLM setup.

Tools:
  list_machines()          the fleet's machines and their roles
  machine_info(host)       GPU (name, VRAM total / used, driver), RAM, CPU, cores, free disk, OS of one listed machine
  tqllm_setup_guide()      tqLLM's "choose your setup" guide (models and flags per GPU size, measured speeds)

Safety: the host must be one of MACHINES (no free-form host); every command is a fixed argv run over ssh with BatchMode
(no shell built from model input, no arguments from the model reach a command). Nothing is written anywhere.
"""
import json
import os
import subprocess

from mcp.server.mcpserver import MCPServer

# The fleet lives outside the repo: MACHINE_INFO_FILE (default ~/.config/tqarena/machine-info.json), e.g.
# {"gpu-box": {"host": "192.0.2.20", "role": "GPU server"}, "desk": {"host": "192.0.2.10", "role": "this host", "local": true}}
_FILE = os.path.expanduser(os.environ.get("MACHINE_INFO_FILE", "~/.config/tqarena/machine-info.json"))
_FLEET = json.load(open(_FILE)) if os.path.isfile(_FILE) else {}
MACHINES = {k: (v["host"], v.get("role", "")) for k, v in _FLEET.items()}
LOCAL = {v["host"] for v in _FLEET.values() if v.get("local")}  # the Arena's own host: run locally, no ssh
COMMANDS = [
    ("gpu", ["nvidia-smi", "--query-gpu=name,memory.total,memory.used,driver_version", "--format=csv,noheader"]),
    ("ram", ["free", "-h"]),
    ("cpu", ["sh", "-c", "lscpu | grep -E '^(Model name|Socket|Core|Thread)'"]),
    ("cores", ["nproc"]),
    ("disk", ["df", "-h", "/"]),
    ("os", ["sh", "-c", "uname -srm; grep -E '^PRETTY_NAME' /etc/os-release"]),
]
GUIDE = os.path.expanduser(os.environ.get("MACHINE_INFO_TQLLM", "~/code/tqllm"))  # a copy of the tqLLM repository

mcp = MCPServer("machine-info")


def _run(addr, argv):
    cmd = argv if addr in LOCAL else ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", addr, " ".join(
        a if a.replace("-", "").replace("=", "").replace(",", "").replace("_", "").replace("/", "").isalnum()
        else "'" + a.replace("'", "'\\''") + "'" for a in argv)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
        return (r.stdout or r.stderr).strip()[:2000]
    except Exception as e:  # unreachable host, missing tool
        return f"unavailable ({type(e).__name__})"


@mcp.tool()
def list_machines() -> str:
    """The fleet's machines (ids for machine_info) and what each is."""
    return "\n".join(f"{k}: {addr} - {role}" for k, (addr, role) in MACHINES.items()) or f"No machines listed: add them to {_FILE}"


@mcp.tool()
def machine_info(host: str) -> str:
    """Hardware of one fleet machine: GPU name, VRAM total / used, driver, RAM, CPU, cores, free disk, OS.
    host: a machine id from list_machines, for example "gpu-box"."""
    key = host.strip().split(".")[-1]
    if key not in MACHINES:
        return f"unknown machine '{host}'; known: {', '.join(MACHINES)}"
    addr, role = MACHINES[key]
    out = [f"machine {key} ({addr}): {role}"]
    for name, argv in COMMANDS:
        out.append(f"[{name}]\n{_run(addr, argv)}")
    return "\n".join(out)


@mcp.tool()
def tqllm_setup_guide() -> str:
    """tqLLM's guide to picking a model and flags for a GPU (16 / 24 / 32 GB, GB10, Mac), with measured speeds."""
    for ref in ("origin/main", "HEAD"):
        r = subprocess.run(["git", "-C", GUIDE, "show", f"{ref}:docs/guides/choose-your-setup.md"],
                           capture_output=True, text=True, timeout=20)
        if r.returncode == 0:
            return r.stdout[:20000]
    return "guide not available on this host"


if __name__ == "__main__":
    mcp.run()
