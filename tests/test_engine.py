"""The engine that comes with tqArena: nothing is downloaded without a yes, and only our own process is ever stopped."""
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from playwright.sync_api import expect

from conftest import Arena, ROOT, free_port, go
from tq_arena import discovery, engine

FAKE = ROOT / "tests/fake_engine"
SIZE = 4_000_000


@pytest.fixture
def site():
    """The download site: answers the question for a file size and counts the questions."""
    class Files(BaseHTTPRequestHandler):
        def do_HEAD(self):
            self.server.asked.append(self.path)
            self.send_response(200)
            self.send_header("Content-Length", "1000000" if "drafter" in self.path else "3000000")
            self.end_headers()

        def log_message(self, *_):
            pass
    server = HTTPServer(("127.0.0.1", 0), Files)
    server.asked = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


class Installed(Arena):
    """tqArena with the stand-in tqllm package beside it, on an empty home folder."""
    def __init__(self, tmp, site):
        super().__init__(ROOT, tmp / "chats", None)
        self.data.mkdir()
        self.knobs, self.models = tmp / "knobs.json", tmp / "tqllm/models"
        self.settings()
        self.port_wanted = free_port()
        self.env = {"FAKE_ENGINE": str(self.knobs), "TQLLM_HOME": str(tmp / "tqllm"), "HF_ENDPOINT": f"http://127.0.0.1:{site.server_port}",
                    "TQ_ARENA_CODEX_BIN": "/nonexistent"}

    def settings(self, **values):
        fresh = self.knobs.with_suffix(".new")
        fresh.write_text(json.dumps(values))
        fresh.replace(self.knobs)

    def start(self):
        # A full disk of the computer that runs the tests does not matter (test_ten_percent_of_the_disk_stay_free has the rule).
        # Model servers of the computer that runs the tests stay out of sight: their usual ports and the list they keep in the home folder.
        code = (f"import sys; from tq_arena import discovery, engine; engine.KEEP_FREE = 0; engine.PORT = {self.port_wanted}; discovery.PORTS = (); discovery.live_leases = lambda root: (); "
                "from tq_arena import server; server.main()")
        self.log = self.log_path.open("ab")
        env = {**os.environ, **self.env, "TQ_ARENA_DATA_DIR": str(self.data), "TQ_ARENA_TEST_MODE": "0", "PYTHONPATH": f"{ROOT}:{FAKE}"}
        self.process = subprocess.Popen([sys.executable, "-c", code, "--port", str(self.port)], cwd=ROOT, env=env, stdout=self.log, stderr=self.log)
        for _ in range(400):
            assert self.process.poll() is None, self.log_path.read_text()
            try:
                if httpx.get(self.url + "/api/health", timeout=.3).status_code == 200:
                    return self
            except httpx.HTTPError:
                time.sleep(.05)
        raise RuntimeError(self.log_path.read_text())

    def status(self, refresh=False):
        return self.get("/api/local-engine" + ("?refresh=true" if refresh else "")).json()

    def wait(self, phase):
        for _ in range(300):
            now = self.status()
            if now["phase"] == phase:
                return now
            time.sleep(.05)
        raise AssertionError(f"waited for {phase}: {now}\n{self.log_path.read_text()}")

    def agree(self):
        offer = self.status(True)["machine"]
        return self.post("/api/local-engine/start", {"model": offer["model"], "download_bytes": offer["download_bytes"]})

    def engine_process(self):
        return json.loads((self.data / "engine.json").read_text())["process"]


@pytest.fixture
def installed(tmp_path, site):
    app = Installed(tmp_path, site)
    app.start()
    yield app
    app.settings()
    left = app.engine_process() if (app.data / "engine.json").exists() else None
    app.stop()
    if left and engine.started_at(left["pid"]) == left["started"]:
        os.killpg(left["pid"], signal.SIGKILL)


def alive(process):
    return engine.started_at(process["pid"]) == process["started"]


def test_nothing_is_downloaded_or_started_before_the_yes(installed, site):
    now = installed.status()
    offer = now["machine"]
    assert now["phase"] is None and offer["state"] == "offer"
    assert (offer["model"], offer["download_bytes"], offer["fits_disk"]) == ("Test-27B-S", SIZE, True)
    assert offer["folder"] == str(installed.models) and now["chats"] == str(installed.data)
    assert len(site.asked) == 2  # two sizes, no content
    # A yes to something else than what is on offer is no yes.
    for wrong in ({}, {"model": "Test-27B-S", "download_bytes": 1}, {"model": "Other", "download_bytes": SIZE}, []):
        assert installed.post("/api/local-engine/start", wrong).status_code == 409
    time.sleep(.3)
    assert not installed.models.exists() and not (installed.data / "engine.json").exists()


def test_yes_downloads_starts_connects_and_chats(installed):
    installed.settings(pull="hold")
    assert installed.agree().json()["phase"] == "downloading"
    for _ in range(100):
        now = installed.status()
        if now["progress"]["done"]:
            break
        time.sleep(.05)
    assert now["progress"] == {"done": 1_500_000, "total": SIZE}
    assert installed.agree().status_code == 409  # one at a time
    installed.settings(serve="loading")
    now = installed.wait("starting")
    time.sleep(1.2)
    assert installed.status()["phase"] == "starting"  # answering is not enough, it has to have its model
    installed.settings()
    now = installed.wait("running")
    assert now["address"] == f"127.0.0.1:{installed.port_wanted}"
    first, = [e for e in installed.get("/api/config").json()["engines"] if e["id"] == engine.ENGINE_ID]
    assert first["base_url"] == f"http://127.0.0.1:{installed.port_wanted}/v1"
    assert installed.post("/api/local-engine/connect", {}).json() == {"engine_id": engine.ENGINE_ID, "model": "fixture-model"}
    answer = installed.post("/api/chat", {"engine_id": engine.ENGINE_ID, "model": "fixture-model", "messages": [{"role": "user", "content": "hi"}]})
    assert "Fixture response to: hi" in answer.text
    process = installed.engine_process()
    installed.stop()
    assert not alive(process)  # it ends with tqArena


def test_next_start_uses_the_agreed_model_without_a_download(installed, site):
    installed.agree()
    installed.wait("running")
    installed.restart()
    asked = len(site.asked)
    installed.wait("running")
    assert len(site.asked) == asked  # nothing to ask when the files are here
    assert "pull" not in (installed.data / "engine.log").read_text()
    # Stopped by the person: it stays off, also after a restart.
    assert installed.post("/api/local-engine/stop", {}).json()["phase"] is None
    installed.restart()
    time.sleep(.5)
    now = installed.status()
    assert now["phase"] is None and now["machine"]["download_bytes"] == 0


def test_a_new_default_model_is_asked_again(installed):
    installed.agree()
    installed.wait("running")
    installed.stop()
    (installed.models / "Test-27B-S.gguf").unlink()  # like a newer engine that wants another file
    installed.start()
    time.sleep(.5)
    now = installed.status()
    assert now["phase"] is None and now["machine"]["download_bytes"] == 3_000_000


def test_engine_left_by_a_crash_is_found_and_stopped(installed):
    installed.agree()
    installed.wait("running")
    process = installed.engine_process()
    installed.process.kill()
    installed.process.wait()
    assert alive(process)
    installed.process = None
    installed.start()
    installed.wait("running")
    assert installed.engine_process() == process  # the same one, not a second
    installed.post("/api/local-engine/stop", {})
    assert not alive(process)


def test_server_of_somebody_else_is_left_alone(installed):
    """Another server on the usual port: ours takes the next one, and Stop ends only ours."""
    installed.agree()
    installed.wait("running")
    installed.post("/api/local-engine/stop", {})
    with socket.socket() as other:
        other.bind(("127.0.0.1", installed.port_wanted))
        other.listen()
        installed.agree()
        now = installed.wait("running")
        assert int(now["address"].split(":")[1]) >= engine.NEXT_PORT
        saved, = [e for e in installed.get("/api/config").json()["engines"] if e["id"] == engine.ENGINE_ID]
        assert saved["base_url"] == f"http://{now['address']}/v1"  # the connection follows
        installed.post("/api/local-engine/stop", {})
        socket.create_connection(("127.0.0.1", installed.port_wanted), timeout=2).close()


def test_record_with_a_reused_number_stops_nothing(tmp_path):
    """After a restart of the computer the saved number can belong to another program."""
    other = subprocess.Popen(["sleep", "60"], start_new_session=True)
    try:
        def save(path, value):
            path.write_text(json.dumps(value))
        ours = engine.LocalEngine(SimpleNamespace(DATA=tmp_path, _atomic_json=save))
        ours.write(process={"pid": other.pid, "started": "another start", "port": 1})
        ours.end_process()
        assert other.poll() is None and ours.record()["process"] is None
        # A second command on the same folder (tq-arena setup) ends without touching the engine of the first.
        ours.write(process={"pid": other.pid, "started": engine.started_at(other.pid), "port": 1})
        engine.LocalEngine(ours.server).leave()
        assert other.poll() is None
    finally:
        other.kill()
        other.wait()


def test_failures_say_why_and_can_be_tried_again(installed):
    installed.settings(pull="fail")
    installed.agree()
    now = installed.wait("failed")
    assert "Try again" in now["message"] and "the connection was lost" in now["log"]
    assert now["machine"]["download_bytes"] == 1_000_000  # the first file is kept
    installed.settings(pull="hold")
    assert installed.agree().json()["progress"]["total"] == 1_000_000  # only what is missing counts
    installed.post("/api/local-engine/stop", {})
    installed.settings(serve="fail")
    installed.agree()
    now = installed.wait("failed")
    if now["machine"]["download_bytes"]:
        now = installed.wait("failed")
    for _ in range(100):
        if "out of memory" in now["log"]:
            break
        time.sleep(.05)
        now = installed.status()
    assert now["message"] == "The model did not start." and "CUDA out of memory" in now["log"]
    installed.settings()
    installed.agree()
    installed.wait("running")
    os.killpg(installed.engine_process()["pid"], signal.SIGKILL)
    assert installed.wait("failed")["message"] == "The model stopped by itself."


def test_stop_ends_a_download_and_keeps_what_is_there(installed):
    installed.settings(pull="hold")
    installed.agree()
    process = installed.engine_process()
    while not installed.status()["progress"]["done"]:
        time.sleep(.05)
    assert installed.post("/api/local-engine/stop", {}).json()["phase"] is None
    assert not alive(process) and list(installed.models.rglob("*.incomplete"))
    if sys.platform == "linux":
        assert not Path(f"/proc/{process['pid']}").exists()  # no dead entry is left either


def test_locked_and_foreign_requests_are_refused(installed):
    """Without a sign-in only this computer may start a download, also when the page is open to the network."""
    for path, method in (("", "GET"), ("/start", "POST"), ("/stop", "POST"), ("/connect", "POST")):
        answer = httpx.request(method, installed.url + "/api/local-engine" + path, headers={"Host": "192.0.2.7:7860"}, json={})
        assert answer.status_code == 403 and "Only the owner" in answer.text
    made = httpx.post(installed.url + "/api/auth/setup", json={"username": "owner1", "password": "a long password"}, timeout=20)
    owner = {"cookies": dict(made.cookies), "headers": {"X-Arena-CSRF": made.json()["csrf"]}}
    assert installed.get("/api/local-engine").status_code == 401
    assert httpx.get(installed.url + "/api/local-engine", cookies=owner["cookies"]).status_code == 200
    account = httpx.post(installed.url + "/api/team/users", json={"username": "member1", "password": "another password"}, timeout=20, **owner)
    assert account.status_code == 201, account.text
    login = httpx.post(installed.url + "/api/auth/login", json={"username": "member1", "password": "another password"}, timeout=20)
    member = {"cookies": dict(login.cookies), "headers": {"X-Arena-CSRF": login.json()["csrf"]}}
    assert httpx.get(installed.url + "/api/local-engine", cookies=member["cookies"]).status_code == 403
    assert httpx.post(installed.url + "/api/local-engine/start", json={}, **member).status_code == 403


# What a computer can run

def machine(tmp_path, card="595.99, NVIDIA Test Card, 16311", **changes):
    (tmp_path / "tqserve").touch()
    problem = lambda text, libcuda: None if text.strip() else "no NVIDIA driver found"
    return SimpleNamespace(**{"server": lambda: tmp_path / "tqserve", "models_dir": lambda: tmp_path / "models", "gpu_query": lambda: card, "libcuda_loads": lambda: True,
                              "driver_problem": problem, "linux_plan": lambda vram: ([("a/b", f"Model-{vram:.0f}.gguf")], []),
                              "plan": lambda: [("a/b", "Mac.gguf")], **changes})


def test_offer_follows_the_card(tmp_path, monkeypatch):
    monkeypatch.setattr(engine.sys, "platform", "linux")
    monkeypatch.setattr(engine, "is_wsl", lambda: False)
    monkeypatch.setattr(engine, "remote_size", lambda repo, name: 13_000)
    monkeypatch.setattr(engine, "memory_gb", lambda: 120.0)
    monkeypatch.setattr(engine, "disk", lambda folder: (500_000, 1_000_000))
    assert engine.inspect(machine(tmp_path))["model"] == "Model-16"
    for small in ("8188", "12288"):
        found = engine.inspect(machine(tmp_path, f"595.99, NVIDIA Small, {small}"))
        assert found["state"] == "no_model" and "no tested model for NVIDIA Small" in found["message"]
    shared = engine.inspect(machine(tmp_path, "580.1, NVIDIA Shared, [N/A]"))  # the chip uses the main memory
    assert shared["model"] == "Model-0" and shared["machine"]["memory_gb"] == 120
    none = engine.inspect(machine(tmp_path, ""))
    assert none == {"state": "driver", "message": "No NVIDIA driver found. Without such a card, connect a model server on another computer."}
    monkeypatch.setattr(engine, "is_wsl", lambda: True)
    assert "in Windows" in engine.inspect(machine(tmp_path, ""))["message"]
    assert "another computer" in engine.inspect(machine(tmp_path, ""))["message"]
    assert engine.inspect(machine(tmp_path, linux_plan=None, server=lambda: tmp_path / "gone"))["state"] == "unsupported"


def test_mac_offer_and_small_mac(tmp_path, monkeypatch):
    monkeypatch.setattr(engine.sys, "platform", "darwin")
    monkeypatch.setattr(engine, "remote_size", lambda repo, name: 17_000)
    monkeypatch.setattr(engine, "memory_gb", lambda: 24.0)
    assert engine.inspect(machine(tmp_path))["model"] == "Mac"
    monkeypatch.setattr(engine, "memory_gb", lambda: 16.0)
    assert engine.inspect(machine(tmp_path))["state"] == "no_model"
    monkeypatch.setattr(engine, "memory_gb", lambda: 24.0)

    def no_network():
        raise SystemExit("tqllm: none is reachable")
    assert engine.inspect(machine(tmp_path, plan=no_network))["state"] == "offline"


def test_ten_percent_of_the_disk_stay_free(tmp_path, monkeypatch):
    monkeypatch.setattr(engine.sys, "platform", "linux")
    monkeypatch.setattr(engine, "remote_size", lambda repo, name: 13_000)
    for free, fits in ((113_000, True), (112_999, False)):
        monkeypatch.setattr(engine, "disk", lambda folder: (free, 1_000_000))
        assert engine.inspect(machine(tmp_path))["fits_disk"] is fits
    (tmp_path / "models").mkdir()
    (tmp_path / "models/Model-16.gguf").write_bytes(b"x")
    assert engine.inspect(machine(tmp_path))["fits_disk"] is True  # nothing to download


# The command and the data folder

def test_plain_command_opens_the_running_one_or_takes_a_free_port(monkeypatch, capsys, tmp_path):
    opened, server = [], SimpleNamespace(DATA=tmp_path)
    monkeypatch.setattr(discovery, "open_local", lambda server, port, url, *a, **k: opened.append((port, url)))
    monkeypatch.setattr(discovery, "responding", lambda port: port == 7861)
    monkeypatch.setattr(discovery, "port_free", lambda port: port > 7861)
    discovery.launch(server)
    assert opened == [(7861, "http://127.0.0.1:7861/")] and "already running" in capsys.readouterr().out
    monkeypatch.setattr(discovery, "responding", lambda port: False)
    discovery.launch(server)
    assert opened[-1][0] == 7862 and "Ctrl+C stops it" in capsys.readouterr().out


@pytest.mark.skipif(os.name != "posix", reason="needs a terminal device")
@pytest.mark.parametrize("ending", ["ctrl-c", "window closed"])
def test_typed_in_a_terminal_it_serves_and_ends_with_its_engine(tmp_path, site, ending):
    """A real terminal: no options, no browser without a screen, and nothing is left behind."""
    import pty
    app = Installed(tmp_path, site)
    app.settings()
    code = (f"from tq_arena import discovery, engine; engine.PORT = {app.port_wanted}; discovery.PORTS = (); discovery.live_leases = lambda root: (); from tq_arena import server; "
            f"launch = discovery.launch; discovery.launch = lambda s: launch(s, {app.port}); import sys; sys.argv = ['tq-arena']; server.main()")
    env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
    env.update(app.env, TQ_ARENA_DATA_DIR=str(app.data), PYTHONPATH=f"{ROOT}:{FAKE}")
    near, far = pty.openpty()
    process = subprocess.Popen([sys.executable, "-c", code], stdin=far, stdout=far, stderr=far, env=env, cwd=ROOT, start_new_session=True)
    try:
        for _ in range(400):
            if discovery.responding(app.port):
                break
            time.sleep(.05)
        app.agree()
        app.wait("running")
        engine_process = app.engine_process()
        process.send_signal(signal.SIGINT if ending == "ctrl-c" else signal.SIGHUP)
        process.wait(timeout=30)
        assert not alive(engine_process)
        text = os.read(near, 65536).decode()
        assert "Keep this window open" in text and f"http://127.0.0.1:{app.port}/" in text
    finally:
        process.kill()
        os.close(near)
        os.close(far)


def test_installed_copy_keeps_chats_in_the_home_folder(tmp_path):
    import shutil
    env = {k: v for k, v in os.environ.items() if k != "TQ_ARENA_DATA_DIR"}
    code = "from tq_arena import server; print(server.DATA); print(server.CHECKOUT)"
    shutil.copytree(ROOT / "tq_arena", tmp_path / "site-packages/tq_arena", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "static", tmp_path / "site-packages/tq_arena/static")
    for folder, expected in ((tmp_path / "site-packages", [str(tmp_path / ".tqarena"), "False"]), (ROOT, [str(ROOT / "data"), "True"])):
        out = subprocess.run([sys.executable, "-c", code], env={**env, "HOME": str(tmp_path), "PYTHONPATH": str(folder)}, cwd=tmp_path,
                             capture_output=True, text=True, check=True).stdout.split()
        assert out == expected


# The page

@pytest.fixture
def screen(browser, installed):
    context = browser.new_context(viewport={"width": 1280, "height": 900})
    page = context.new_page()
    page.goto(installed.url)
    page.locator(".pane").first.wait_for()
    yield page
    context.close()


@pytest.mark.e2e
@pytest.mark.critical
def test_first_screen_from_offer_to_first_answer(screen, installed):
    card = screen.locator(".onboarding .local-engine")
    expect(card).to_contain_text("Test-27B-S")
    for text in ("Chosen for NVIDIA Test Card (16 GB)", "Download", "Free on the disk", str(installed.models), str(installed.data)):
        expect(card).to_contain_text(text)
    installed.settings(pull="hold")
    card.get_by_role("button", name="Download and start").click()
    expect(card).to_contain_text("Downloading the model")
    expect(card.locator("progress")).to_have_attribute("max", str(SIZE))
    stop = card.get_by_role("button", name="Stop the download")
    stop.focus()
    screen.wait_for_timeout(1500)
    expect(stop).to_be_focused()  # the moving numbers do not take the focus away
    installed.settings(serve="loading")
    expect(card).to_contain_text("Starting the model")
    installed.settings()
    expect(screen.locator(".chat-welcome")).to_be_visible()  # no further press
    expect(screen.locator(".welcome-status")).to_contain_text("tqLLM on this computer")
    expect(screen.locator(".chat-welcome")).not_to_contain_text("Make a picture")  # nothing here draws pictures
    screen.locator("#prompt").fill("hello")
    screen.locator("#send").click()
    expect(screen.locator(".msg").last).to_contain_text("Fixture response to: hello")


@pytest.mark.e2e
def test_settings_show_the_places_and_stop_the_engine(screen, installed):
    installed.agree()
    installed.wait("running")
    process = installed.engine_process()
    screen.reload()
    go(screen, "settings", "connections")
    card = screen.locator("#engLocal .local-engine")
    expect(card).to_contain_text(str(installed.data))
    card.get_by_role("button", name="Stop the model").click()
    expect(card.get_by_role("button", name="Start", exact=True)).to_be_visible()
    assert not alive(process)
    card.get_by_role("button", name="Start", exact=True).click()
    card.get_by_role("button", name="Start chatting").click()
    expect(screen.locator(".chat-welcome")).to_be_visible()


@pytest.mark.e2e
def test_a_model_that_becomes_ready_does_not_close_settings(screen, installed):
    """The page went to the chat by itself, also when somebody had just opened Settings."""
    installed.agree()
    installed.wait("running")
    held = []
    screen.route("**/api/local-engine/connect", lambda route: held.append(route))
    screen.reload()
    for _ in range(100):
        if held:
            break
        screen.wait_for_timeout(50)
    go(screen, "settings", "connections")
    with screen.expect_response("**/api/profiles"):
        held[0].continue_()
    screen.wait_for_timeout(500)
    expect(screen.locator("#engLocal .local-engine")).to_be_visible()
    go(screen, "chat")
    expect(screen.locator(".welcome-status")).to_contain_text("tqLLM on this computer")


@pytest.mark.e2e
def test_saved_chat_waits_for_the_model_at_the_next_start(screen, installed):
    installed.agree()
    installed.wait("running")
    screen.reload()  # it became ready while this page did not know: the empty chat uses it
    expect(screen.locator(".welcome-status")).to_contain_text("tqLLM on this computer")
    screen.locator("#prompt").fill("first")
    screen.locator("#send").click()
    expect(screen.locator(".msg").last).to_contain_text("Fixture response to: first")
    installed.settings(serve="loading")
    installed.restart()
    screen.reload()
    down = screen.locator(".pane .eng-down")
    expect(down).to_contain_text("tqLLM on this computer is loading its model")
    installed.settings()
    expect(down).to_be_hidden()  # it goes on by itself
    screen.locator("#prompt").fill("second")
    screen.locator("#send").click()
    expect(screen.locator(".msg").last).to_contain_text("Fixture response to: second")


@pytest.mark.e2e
def test_page_says_what_is_missing(screen, installed):
    card = screen.locator(".onboarding .local-engine")
    expect(card).to_be_visible()
    installed.settings(card="535.1, NVIDIA Test Card, 16311\n")
    card.get_by_role("button", name="Download and start").click()  # the driver went away after the offer was shown
    expect(card).to_contain_text("The driver is older than 580")
    installed.settings(card="595.1, NVIDIA Test Card, 8188\n")
    card.get_by_role("button", name="Check again").click()
    expect(card).to_contain_text("no tested model for NVIDIA Test Card with 8 GB")
    installed.settings(serve="fail")
    card.get_by_role("button", name="Check again").click()
    card.get_by_role("button", name="Download and start").click()
    expect(card).to_contain_text("The model did not start.")
    card.get_by_text("Details").click()
    expect(card).to_contain_text("CUDA out of memory")
    installed.settings()
    card.get_by_role("button", name="Try again").click()
    expect(screen.locator(".chat-welcome")).to_be_visible()


@pytest.mark.e2e
def test_picture_card_only_with_a_picture_server(page, arena, engine):
    fresh = "sessionStorage.setItem('tqa.test.fresh', '1')"
    page.evaluate(fresh)
    page.reload()
    welcome = page.locator(".chat-welcome")
    expect(welcome).to_contain_text("Ask a question")
    page.wait_for_function("imageStatus.ready !== undefined || imageStatus.message !== undefined")
    expect(welcome).not_to_contain_text("Make a picture")
    engine.image_models = True
    assert arena.put("/api/config", {**arena.get("/api/config").json(), "image_server": engine.url}).status_code == 200
    page.reload()
    expect(page.locator(".chat-welcome")).to_contain_text("Make a picture")
