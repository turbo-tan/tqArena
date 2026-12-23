"""Paced browser recording against the real disposable OpenCode SDK gate."""

from pathlib import Path
import time

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def record(base, sid, native_id, sdk, output):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        context = browser.new_context(
            viewport={"width": 1280, "height": 900},
            record_video_dir=str(output / "walkthrough-video"),
            record_video_size={"width": 1280, "height": 900},
        )
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        def assets(route):
            path = ROOT / "tests/vendor" / route.request.url.split("/")[-1]
            if path.is_file():
                route.fulfill(
                    path=path,
                    content_type="text/css"
                    if path.suffix == ".css"
                    else "application/javascript",
                )
            else:
                route.abort()

        page.route("https://cdnjs.cloudflare.com/**", assets)

        def chapter(title, seconds=4):
            page.evaluate(
                """title=>{let n=document.getElementById('recording-caption');if(!n){n=document.createElement('div');n.id='recording-caption';n.style.cssText='position:fixed;bottom:14px;left:50%;transform:translateX(-50%);z-index:2147483647;background:#101825ed;color:#eef3ff;padding:12px 20px;border:1px solid #7c9cff;border-radius:12px;pointer-events:none;font:15px system-ui;max-width:88vw;text-align:center';document.body.append(n);}n.textContent=title;}""",
                title,
            )
            page.wait_for_timeout(seconds * 1000)

        try:
            page.goto(base)
            page.get_by_label("Username", exact=True).fill("smoke")
            page.get_by_label("Password", exact=True).fill("smoke-only-password-2026")
            page.get_by_role("button", name="Sign in", exact=True).click()
            page.locator(".pane").first.wait_for()
            chapter(
                "tqArena walkthrough | Real OpenCode client, controlled test engine", 4
            )
            page.locator('#chatSidebar [data-place="addins"]').click()
            page.goto(base + "/?view=addins&section=coding")
            page.locator("#providerProfiles .provider-profile").first.wait_for()
            chapter(
                "1. Provider setup: select experts, set a default writer and output budget",
                6,
            )
            page.locator("#moderatorBackend").scroll_into_view_if_needed()
            chapter(
                "One shared moderator chooses speakers. Experts write the answer.", 5
            )
            page.get_by_text("OpenCode settings", exact=True).click()
            page.locator("#providerExportOpencode").scroll_into_view_if_needed()
            chapter(
                "Copy the Pi or OpenCode configuration. Credentials stay in environment variables.",
                5,
            )
            page.locator("#clientsOpen").click()
            page.locator("#clientSession").select_option(sid)
            page.locator("#clientThread summary").first.wait_for()
            page.locator("#clientCompact").uncheck()
            chapter(
                "2. Drop into a real running OpenCode session; watching makes no model calls",
                6,
            )
            page.locator("#clientFollowup").fill("Follow-up delivered from Arena")
            chapter(
                "3. Send a follow-up. OpenCode keeps tool execution and approvals.", 4
            )
            page.locator("#clientSend").click()
            page.wait_for_function(
                "document.getElementById('clientCommands').textContent.includes('acknowledged')"
            )
            page.wait_for_function(
                "[...document.querySelectorAll('#clientThread [data-role=assistant]')].some(n=>n.textContent.includes('Follow-up delivered from Arena'))"
            )
            chapter(
                "OpenCode acknowledged the message and returned this assistant reply", 5
            )
            details = page.locator("#clientTraces").locator("..")
            details.evaluate("(n)=>n.open=true")
            page.locator("#clientTraces").scroll_into_view_if_needed()
            chapter(
                "Routing and review traces are separate from the client conversation", 4
            )
            details.evaluate("(n)=>n.open=false")
            slow = {
                "model": {"providerID": "tq-arena", "modelID": "arena-auto"},
                "parts": [{"type": "text", "text": "SLOW " + ("waiting " * 200)}],
            }
            sdk.post(
                "/session/" + native_id + "/prompt_async", json=slow
            ).raise_for_status()
            page.wait_for_function(
                "document.getElementById('clientState').textContent.includes('Working')"
            )
            page.locator("#clientStop").scroll_into_view_if_needed()
            chapter("4. Stop aborts the running OpenCode turn", 3)
            page.locator("#clientStop").click()
            for _ in range(100):
                if (
                    sdk.get("/session/status")
                    .json()
                    .get(native_id, {"type": "idle"})["type"]
                    == "idle"
                ):
                    break
                time.sleep(0.05)
            else:
                raise AssertionError("Native OpenCode did not stop")
            page.wait_for_function(
                "document.getElementById('clientCommands').textContent.includes('stop: acknowledged')"
            )
            chapter("Stopped and acknowledged by the native OpenCode SDK", 4)
            page.set_viewport_size({"width": 430, "height": 900})
            page.locator("#clientPanel").evaluate("(n)=>n.scrollTop=0")
            page.locator("#clientCompact").check()
            chapter("5. Compact mobile view: expand only the messages you need", 6)
            page.locator("#clientPanel").screenshot(
                path=str(output / "walkthrough-mobile.png")
            )
            page.set_viewport_size({"width": 1280, "height": 900})
            page.locator("#clientsClose").scroll_into_view_if_needed()
            page.locator("#clientsClose").click()
            chapter(
                "Leave closes the viewer. It does not terminate your OpenCode session.",
                4,
            )
            assert not errors, errors
        finally:
            video = page.video
            context.close()
            video.save_as(str(output / "arena-walkthrough.webm"))
            browser.close()
