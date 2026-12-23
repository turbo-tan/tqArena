"""Task-scoped filesystem and execution tools for Loom's built-in worker."""

import asyncio
import json
import os
from pathlib import Path
import re
import shutil
import uuid


def image():
    value = os.getenv("TQ_ARENA_CODE_IMAGE", "")
    if shutil.which("docker") and os.getuid() != 0 and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._/:@-]{0,250}", value):
        return value
    return None


def schema(name, description, fields):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "required": list(fields), "additionalProperties": False,
                       "properties": {key: {"type": "string"} for key in fields}},
    }}


TOOLS = {
    "workspace_write": schema("workspace_write", "Replace a UTF-8 text file in this task's workspace.", ("path", "content")),
    "workspace_read": schema("workspace_read", "Read a UTF-8 text file in this task's workspace.", ("path",)),
    "workspace_shell": schema("workspace_shell", "Run a shell script in this task's network-disabled container.", ("code",)),
    "workspace_python": schema("workspace_python", "Run Python in this task's network-disabled container.", ("code",)),
}

FILE_ACTION = """
import sys
from pathlib import Path
action, name = sys.argv[1:]
root = Path('/workspace')
path = (root / name).resolve()
if path == root or not path.is_relative_to(root):
    sys.exit('Path must be inside the task workspace')
if action == 'workspace_read':
    with path.open('rb') as file:
        sys.stdout.buffer.write(file.read(16000))
else:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('wb') as file:
        file.write(sys.stdin.buffer.read(32768))
    print('Saved ' + name)
"""


async def run(data_dir, task_id, name, args):
    selected_image = image()
    if not selected_image:
        raise ValueError("Task containers require Docker and TQ_ARENA_CODE_IMAGE")
    if not re.fullmatch(r"[a-f0-9]{32}", task_id):
        raise ValueError("Invalid task ID")
    fields = TOOLS[name]["function"]["parameters"]["required"]
    if set(args) != set(fields) or any(not isinstance(v, str) for v in args.values()):
        raise ValueError("Invalid workspace arguments")
    script = args.get("code", args.get("content", "")).encode()
    if len(script) > 32768:
        raise ValueError("Input exceeds 32 KiB")
    root = Path(data_dir).resolve() / "task-workspaces"
    root.mkdir(mode=0o700, exist_ok=True)
    path = root / task_id
    path.mkdir(mode=0o700, exist_ok=True)
    if root.is_symlink() or path.is_symlink():
        raise ValueError("Invalid task workspace directory")
    docker_config = root / ".docker-client"
    docker_config.mkdir(mode=0o700, exist_ok=True)
    if docker_config.is_symlink() or "," in str(path):
        raise ValueError("Invalid Docker workspace configuration")
    docker = ["docker", "--config", str(docker_config), "--host", "unix:///var/run/docker.sock"]
    name_arg = "tqa-task-" + uuid.uuid4().hex
    mount = f"type=bind,src={path},dst=/workspace"
    if name == "workspace_read":
        mount += ",readonly"
    command = docker + [
        "run", "--name", name_arg, "--rm", "--pull=never", "--network", "none", "--read-only",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--pids-limit", "32",
        "--memory", "256m", "--memory-swap", "256m", "--cpus", "1", "--ulimit", "fsize=8388608",
        "--user", f"{os.getuid()}:{os.getgid()}", "--tmpfs", "/tmp:rw,noexec,nosuid,size=16m",
        "--mount", mount, "--workdir", "/workspace", "-i",
    ]
    if name in {"workspace_read", "workspace_write"}:
        file_path = args["path"]
        if not file_path or len(file_path) > 512 or "\x00" in file_path or Path(file_path).is_absolute():
            raise ValueError("Use a workspace-relative file path")
        command += ["--entrypoint", "python3", selected_image, "-I", "-c", FILE_ACTION, name, file_path]
    elif name == "workspace_python":
        command += ["--entrypoint", "python3", selected_image, "-I", "-"]
    else:
        command += ["--entrypoint", "/bin/sh", selected_image, "-s"]
    proc = await asyncio.create_subprocess_exec(
        *command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )
    try:
        async with asyncio.timeout(20):
            proc.stdin.write(script)
            proc.stdin.close()
            output = bytearray()
            while chunk := await proc.stdout.read(4096):
                output.extend(chunk)
                if len(output) > 16384:
                    raise ValueError("Container output exceeded 16 KiB")
            code = await proc.wait()
        return json.dumps({"exit_code": code, "output": output.decode(errors="replace")})
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        cleanup = await asyncio.create_subprocess_exec(
            *docker, "rm", "-f", name_arg, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            await asyncio.wait_for(cleanup.wait(), 5)
        except TimeoutError:
            cleanup.kill()
            await cleanup.wait()
