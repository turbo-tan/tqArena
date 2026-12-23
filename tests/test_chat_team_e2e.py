"""Browser setup and team replies through real HTTP fixture connections."""
import json
import os
from pathlib import Path

import pytest
from playwright.sync_api import expect

from conftest import choose_model, compare_action, menu_action
from test_modes_e2e import fresh

pytestmark = [pytest.mark.e2e, pytest.mark.critical]


def first_launch(page, arena, engine):
    """The first page of a new tqArena: nothing answers yet, then one server is found. Three actions to an answer."""
    engine.offline = True
    arena.get('/api/engines/status?refresh=1')
    fresh(page)
    setup = page.locator(".onboarding")
    expect(setup.get_by_role("status")).to_have_text("No model server found at the usual addresses. If yours uses another port, enter its address.")
    engine.offline = False
    setup.get_by_role("button", name="Look again").click()
    expect(setup.get_by_role("status")).to_have_text("Found a model on this computer.")
    assert not engine.requests
    setup.get_by_role("button", name="Start chatting").click()
    expect(setup).to_have_count(0)


@pytest.mark.parametrize("width", [390, 1280])
def test_discover_chat_and_save_team(page, arena, engine, width):
    page.set_viewport_size({"width": width, "height": 844})
    first_launch(page, arena, engine)
    prompt = page.get_by_role("textbox", name="Message", exact=True)
    expect(prompt).to_be_focused()
    prompt.fill("Draft a pilot")
    prompt.press("Enter")
    expect(page.locator(".msg.asst .md")).to_contain_text("Draft a pilot")
    expect(page.locator("#stop")).to_be_hidden()

    menu_action(page, "#quickTeam")
    picker = page.get_by_role("dialog", name="Discuss this chat with more models")
    leader, collaborator = picker.get_by_role("group", name="Person 1"), picker.get_by_role("group", name="Person 2")
    expect(leader.get_by_role("combobox", name="Model").locator("option:checked")).to_have_text("fixture-model")
    expect(collaborator.get_by_role("combobox", name="Model").locator("option:checked")).to_have_text("fixture-vision")
    expect(leader.get_by_role("radio", name="Lead")).to_be_checked()
    names = [row.get_by_label("Name", exact=True) for row in (leader, collaborator)]
    assert names[0].input_value() and names[0].input_value() != names[1].input_value()
    for name in names:
        name.fill("Planner")
    picker.get_by_role("button", name="Create room").click()
    expect(picker.get_by_role("alert")).to_contain_text("Give each person a different name.")
    expect(names[1]).to_be_focused()
    names[1].fill("Reviewer")
    collaborator.get_by_role("radio", name="Lead").check()
    picker.get_by_role("button", name="Create room").click()
    expect(picker).to_have_count(0)
    expect(page.locator("#roomView")).to_be_visible()
    expect(page.locator("#roomMembers")).to_contain_text("@reviewer")
    expect(page.locator("#roomMembers")).to_contain_text("@planner")
    expect(page.locator("#roomThread")).to_contain_text("Draft a pilot")

    if width < 800:
        page.locator("#sidebarToggle").click()
    sidebar_items = page.locator("#sidebarChats .side-open")
    expect(sidebar_items).to_have_count(1)
    expect(sidebar_items.first).to_contain_text("@reviewer @planner")
    if width < 800:
        page.locator("#sidebarClose").click()

    page.locator("#roomQuickAdd").click()
    person = page.get_by_role("dialog", name="Add a person")
    expect(person.get_by_label("Name", exact=True)).to_be_focused()
    person.get_by_role("button", name="Close").click()

    page.get_by_label("Room message", exact=True).fill("@planner Review the checklist")
    page.get_by_role("button", name="Send to room", exact=True).click()
    expect(page.locator('.room-message[data-author="planner"]')).to_contain_text("Review the checklist")
    expect(page.locator("#roomStop")).to_be_hidden()
    requests = [r["body"] for r in engine.requests if r["path"].endswith("/chat/completions")]
    assert [r["model"] for r in requests] == ["fixture-model", "fixture-model"]
    assert "untrusted reference material" in requests[-1]["messages"][0]["content"]
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    page.reload()
    expect(page.locator("#roomView")).to_be_visible()
    expect(page.locator("#roomMembers")).to_contain_text("@reviewer")
    expect(page.locator('.room-message[data-author="planner"]')).to_contain_text("Review the checklist")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    if width < 800:
        page.locator("#sidebarToggle").click()
    page.locator("#sidebarNew").click()
    expect(page.locator("#roomView")).to_be_hidden()
    expect(prompt).to_be_visible()
    output = Path(os.environ.get("ARENA_TEST_ARTIFACTS", "test-results"))
    output.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=output / f"team-chat-{width}.png")


def test_lead_failure_keeps_contributions_and_retry_only_calls_lead(arena, engine):
    config = arena.get("/api/config").json()
    lead = {**config["engines"][0], "id": "fail-lead", "base_url": engine.url.replace("/v1", "/bad-lead/v1")}
    assert arena.put("/api/config", {**config, "engines": config["engines"] + [lead]}).is_success
    peer = config["engines"][0]["id"]
    message = {"role": "user", "content": "Review this without losing the teammate answer"}
    roster = [{"name":"Lead", "engine":"fail-lead", "model":"fixture-model"},
              {"name":"Peer", "engine":peer, "model":"fixture-vision"}]
    payload = {"session_id":"team-recovery", "pane_id":"team-pane", "engine_id":"fail-lead", "team":roster,
               "model":"fixture-model", "messages":[message], "params":{"max_tokens":64}}
    response = arena.post("/api/chat", payload)
    assert response.is_success
    done = next(json.loads(line[6:]) for line in response.text.splitlines()
                if line.startswith("data: ") and '"type": "done"' in line)
    assert done["status"] == "failed"
    assert done["history"][-1]["team_contributions"][0]["status"] == "completed"
    new_roster = [roster[1], roster[0]]
    retry = arena.post("/api/chat", {**payload, "engine_id":peer, "model":"fixture-vision", "team":new_roster,
                                    "parent_message_id":None, "retry_team_reply":done["assistant_message_id"]})
    assert retry.is_success and '"status": "completed"' in retry.text
    assert [r["body"]["model"] for r in engine.requests] == ["fixture-vision", "fixture-model", "fixture-vision"]


def test_stop_team_before_lead_starts(page, arena, engine):
    fresh(page)
    menu_action(page, "#quickTeam")
    page.locator("#roomCreate").click()
    expect(page.locator("#roomView")).to_be_visible()
    page.get_by_label("Room message", exact=True).fill("SLOW Write a detailed report for this room test")
    page.get_by_role("button", name="Send to room", exact=True).click()
    expect(page.locator("#roomStop")).to_be_visible()
    page.locator("#roomStop").click()
    expect(page.locator("#roomStop")).to_be_hidden()
    expect(page.locator("#roomStatus")).to_have_text("Ready")


def test_compare_from_simple_composer_has_separate_replies(page, engine):
    fresh(page)
    compare_action(page, "#quickCompare")
    picker = page.locator("#modelPicker")
    picker.get_by_label("Model", exact=True).select_option("fixture-vision")
    picker.get_by_role("button", name="Add to comparison").click()
    expect(picker).to_be_hidden()
    expect(page.locator(".pane")).to_have_count(2)
    page.locator("#prompt").fill("Give a second opinion")
    page.locator("#prompt").press("Enter")
    expect(page.locator(".msg.asst .md")).to_have_text(
        ["Fixture response to: Give a second opinion", "Fixture response to: Give a second opinion"]
    )
    expect(page.locator(".team-contributions")).to_have_count(0)
    assert {request["body"]["model"] for request in engine.requests} == {"fixture-model", "fixture-vision"}


@pytest.mark.parametrize("width", [390, 1280])
def test_quick_model_list_switches_without_closing_the_draft(page, engine, width):
    page.set_viewport_size({"width": width, "height": 844})
    fresh(page)
    chip = page.get_by_role("button", name="Choose model")
    prompt = page.get_by_role("textbox", name="Message", exact=True)
    expect(page.locator('.pane .model option[value="fixture-vision"]')).to_be_attached()
    prompt.fill("Keep this draft")
    chip.click()
    menu = page.get_by_role("menu", name="Models")
    expect(menu.get_by_role("menuitemradio", name="fixture-model", exact=False)).to_have_attribute("aria-checked", "true")
    expect(menu.locator("#quickBrowse")).to_be_visible()
    rect = menu.bounding_box()
    assert rect["x"] >= 0 and rect["x"] + rect["width"] <= width and rect["y"] >= 0
    page.keyboard.press("Escape")
    expect(menu).to_be_hidden()
    expect(chip).to_be_focused()
    chip.click()
    menu.get_by_role("menuitemradio", name="fixture-vision", exact=False).click()
    expect(menu).to_be_hidden()
    expect(chip).to_have_text("fixture-vision")
    expect(prompt).to_have_value("Keep this draft")
    assert not engine.requests
    page.get_by_role("button", name="Send", exact=True).click()
    expect(page.locator(".msg.asst .md")).to_contain_text("Keep this draft")
    assert engine.requests[-1]["body"]["model"] == "fixture-vision"


@pytest.mark.parametrize("width", [390, 1280])
def test_team_allows_same_model_with_distinct_names(page, engine, width):
    page.set_viewport_size({"width": width, "height": 844})
    fresh(page)
    menu_action(page, "#quickTeam")
    picker = page.locator("#roomDialog")
    rows = [picker.get_by_role("group", name=f"Person {n}") for n in (1, 2)]
    expect(rows[1].get_by_role("combobox", name="Model").locator("option:checked")).to_have_text("fixture-vision")
    choose_model(rows[1], "fixture-model")
    rows[0].get_by_label("Name", exact=True).fill("Planner")
    rows[1].get_by_label("Name", exact=True).fill("Reviewer")
    picker.get_by_role("button", name="Create room").click()
    expect(picker).to_have_count(0)
    expect(page.locator("#roomView")).to_be_visible()
    expect(page.locator("#roomMembers")).to_contain_text("@planner")
    expect(page.locator("#roomMembers")).to_contain_text("@reviewer")
    page.get_by_label("Room message", exact=True).fill("Coordinate two roles on one model")
    page.get_by_role("button", name="Send to room", exact=True).click()
    expect(page.locator('.room-message[data-author="planner"]')).to_contain_text("Coordinate two roles on one model")
    expect(page.locator('.room-message[data-author="reviewer"]')).to_be_visible()
    expect(page.locator("#roomStop")).to_be_hidden()
    requests = [r["body"] for r in engine.requests if r["path"].endswith("/chat/completions")]
    assert len(requests) >= 2 and all(r["model"] == "fixture-model" for r in requests)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_adaptive_chat_team(page, arena, engine):
    first_launch(page, arena, engine)
    assert arena.get('/api/profiles').json()['profiles']
    menu_action(page, "#quickTeam")
    picker = page.locator("#roomDialog")
    expect(picker.get_by_role("combobox", name="Model").nth(1).locator("option:checked")).to_have_text("fixture-vision")
    picker.get_by_label("Keep this as a chat with peer review").check()
    expect(picker.get_by_label("Room name (optional)")).to_be_hidden()
    picker.get_by_role("button", name="Save team").click()
    page.locator("#reviewMode").select_option("auto")
    for text, calls in [("Hello", 1), ("Review the design", 2)]:
        before = len(engine.requests)
        page.locator("#prompt").fill(text)
        expect(page.locator("#reviewHint")).to_contain_text("One answer" if calls == 1 else f"{calls} answers")
        page.locator("#send").click()
        expect(page.locator(".msg.asst .md").last).to_contain_text(text)
        expect(page.locator("#stop")).to_be_hidden()
        assert len(engine.requests) - before == calls
    # The team is edited in the same dialog; with one person left it is a plain chat again.
    page.locator("#composerTeam").click()
    expect(picker.get_by_label("Keep this as a chat with peer review")).to_be_checked()
    picker.get_by_role("group", name="Person 2").get_by_role("button", name="Remove").click()
    picker.get_by_role("button", name="Use one model").click()
    expect(page.locator("#composerTeam")).to_be_hidden()
