import json
import threading
import time

import pytest
from websockets.sync.client import connect

from conftest import go
from test_arena_provider import configured as configured

pytestmark = [pytest.mark.e2e, pytest.mark.critical]


@pytest.fixture
def page(browser, arena, configured, tmp_path):
    from pathlib import Path
    import os

    output = Path(os.environ.get("ARENA_E2E_OUT", str(tmp_path / "evidence")))
    output.mkdir(parents=True, exist_ok=True)
    context = browser.new_context(
        viewport={"width": 1180, "height": 850}, record_video_dir=str(output / "video")
    )

    def assets(route):
        path = Path(__file__).parent / "vendor" / route.request.url.split("/")[-1]
        if path.exists():
            route.fulfill(
                path=path,
                content_type="text/css"
                if path.suffix == ".css"
                else "application/javascript",
            )
        else:
            route.abort()

    context.route("https://cdnjs.cloudflare.com/**", assets)
    context.tracing.start(screenshots=True, snapshots=True, sources=True)
    page = context.new_page()
    try:
        yield page
    finally:
        page.screenshot(path=str(output / "provider-ui.png"))
        context.tracing.stop(path=str(output / "provider-trace.zip"))
        context.close()


def test_provider_setup_and_attached_session(page, arena, configured):
    owner, caller, profiles, key = configured
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(arena.url)
    page.get_by_label("Username", exact=True).fill("owner")
    page.get_by_label("Password", exact=True).fill("provider-fixture-password-2026")
    page.get_by_role("button", name="Sign in", exact=True).click()
    go(page, "addins")
    page.locator("#extrasList").get_by_role("article", name="Coding tools").get_by_role("button", name="Open").click()
    page.locator("#providerProfiles .provider-profile").first.wait_for()
    assert page.locator("#providerProfiles .provider-profile").count() == 2
    import os
    from pathlib import Path

    evidence = Path(os.environ.get("ARENA_E2E_OUT", "/tmp/arena-provider-ui"))
    evidence.mkdir(parents=True, exist_ok=True)
    page.locator("#codingPage").screenshot(
        path=str(evidence / "provider-settings.png")
    )
    page.locator("#providerKeyName").fill("Browser test")
    page.locator("#providerKeyCreate").click()
    page.wait_for_function(
        "document.getElementById('providerNewKey').textContent.includes('tqa_')"
    )
    go(page, "chat")  # a new key is shown once: it is gone after leaving the page
    assert "tqa_" not in page.locator("#dTools").inner_html()
    ready = threading.Event()
    finish = threading.Event()
    received = []

    def connector():
        with connect(arena.url.replace("http", "ws") + "/api/connectors/ws") as ws:
            ws.send(
                json.dumps(
                    {
                        "type": "hello",
                        "key": key["key"],
                        "client": "opencode",
                        "instance": "browser-instance",
                    }
                )
            )
            assert json.loads(ws.recv())["type"] == "welcome"
            ws.send(
                json.dumps(
                    {
                        "type": "snapshot",
                        "sessions": [
                            {
                                "id": "native-browser",
                                "title": "Browser fixture session",
                                "status": "idle",
                                "project": "/fixture",
                                "changes": [{"file": "notes.md", "before": "Old notes", "after": "<new notes>"}],
                                "messages": [
                                    {
                                        "role": "assistant",
                                        "content": "**Formatted response**\n\n- one\n- two\n\n```python\nprint(1)\n```",
                                    }
                                ],
                            }
                        ],
                    }
                )
            )
            ready.set()
            while not finish.is_set():
                try:
                    cmd = json.loads(ws.recv(timeout=0.1))
                except TimeoutError:
                    continue
                received.append(cmd)
                ws.send(json.dumps({"type": "ack", "id": cmd["id"], "ok": True}))

    t = threading.Thread(target=connector)
    t.start()
    try:
        assert ready.wait(5)
        for _ in range(50):
            if owner.get("/api/client-sessions").json()["sessions"]:
                break
            time.sleep(0.02)
        page.set_viewport_size({"width": 390, "height": 844})
        page.locator("#sidebarToggle").click()
        page.locator("#sidebarAgents").get_by_role("button", name="Browser fixture session, Ready").click()
        page.locator("#clientThread summary").first.wait_for()
        page.locator("#clientThread summary").first.click()
        assert (
            page.locator("#clientThread strong").text_content() == "Formatted response"
        )
        assert page.locator("#clientThread li").count() == 2
        page.locator("#clientChanges > summary").click()
        page.get_by_text("notes.md", exact=True).click()
        assert "-Old notes\n+<new notes>" in page.locator("#clientChangeFiles pre").text_content()
        page.locator("#clientFollowup").fill("Continue carefully")
        page.locator("#clientSend").click()
        page.wait_for_function(
            "document.getElementById('clientCommands').textContent.includes('acknowledged')"
        )
        assert (
            received[0]["action"] == "send"
            and received[0]["text"] == "Continue carefully"
        )
        page.locator("#clientStop").click()
        page.wait_for_function(
            "document.getElementById('clientCommands').textContent.includes('stop')"
        )
        page.locator("#clientPanel").screenshot(
            path=str(evidence / "attached-session-mobile.png")
        )
        page.set_viewport_size({"width": 1280, "height": 900})
        page.locator("#clientPanel").screenshot(
            path=str(evidence / "attached-session-desktop.png")
        )
        page.locator("#clientsClose").click()
        assert not errors, errors
    finally:
        finish.set()
        t.join(timeout=5)
