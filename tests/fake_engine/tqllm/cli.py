"""What tq_arena/engine.py uses of the real tqllm.cli, controlled by the file named in FAKE_ENGINE (JSON)."""
import json
import os
import sys
import time
from pathlib import Path

FILES = [("maker/model", "Test-27B-S.gguf", 3_000_000), ("maker/drafter", "drafters/draft.gguf", 1_000_000)]
MIN_DRIVER = 580


def setting(name, default=None):
    return json.loads(Path(os.environ["FAKE_ENGINE"]).read_text()).get(name, default)


def server():
    return Path(__file__)  # any file that is there


def models_dir():
    return Path(os.environ["TQLLM_HOME"]) / "models"


def gpu_query():
    return setting("card", "595.99, NVIDIA Test Card, 16311\n")


def libcuda_loads():
    return True


def driver_problem(text, libcuda):
    if not text.strip():
        return "no NVIDIA driver found"
    return None if int(text.split(".")[0]) >= MIN_DRIVER else "the driver is older than 580"


def linux_plan(vram, flash_next=False):
    return [(repo, name) for repo, name, _ in FILES], []


def plan():
    return [(repo, name) for repo, name, _ in FILES]


def main(args):
    print("tqllm", *args, flush=True)
    if args[0] == "pull":
        for number, (_, name, size) in enumerate(FILES):
            target = models_dir() / name
            if target.exists():
                continue
            part = models_dir() / ".cache/huggingface/download" / (name + ".abc.incomplete")
            part.parent.mkdir(parents=True, exist_ok=True)
            target.parent.mkdir(parents=True, exist_ok=True)
            part.write_bytes(b"x" * (size // 2))
            if setting("pull") == "fail" and number:
                sys.exit("the connection was lost")
            while setting("pull") == "hold":
                time.sleep(0.05)
            part.write_bytes(b"x" * size)
            part.rename(target)
        return
    assert args[:4] == ["serve", "--foreground", "--host", "127.0.0.1"], args
    assert args[args.index("--name") + 1] == "Test-27B-S", args
    if setting("serve") == "fail":
        sys.exit("CUDA out of memory")
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import threading
    from http.server import ThreadingHTTPServer

    from conftest import EngineHandler
    http = ThreadingHTTPServer(("127.0.0.1", int(args[args.index("--port") + 1])), EngineHandler)
    http.requests, http.model_requests, http.lock = [], [], threading.Lock()
    http.image_models, http.release = False, threading.Event()
    http.offline = setting("serve") == "loading"
    if http.offline:
        def wait():
            while setting("serve") == "loading":
                time.sleep(0.05)
            http.offline = False
        threading.Thread(target=wait, daemon=True).start()
    http.serve_forever()


if __name__ == "__main__":
    main(sys.argv[1:])
