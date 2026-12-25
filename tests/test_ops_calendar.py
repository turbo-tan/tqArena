import time
from datetime import datetime
from zoneinfo import ZoneInfo

import duckdb
import pytest
from playwright.sync_api import expect

from conftest import go
from test_node_bookings import checked, ops_arena
from tq_arena.booking_recurrence import RepeatBooking
from tq_arena.store import DuckDBStore


def test_repeat_preserves_local_time_and_skips_weekends():
    zone = ZoneInfo("Europe/London")
    first = datetime(2026, 3, 22, 9, tzinfo=zone)
    repeat = RepeatBooking(frequency="weekly", count=3, timezone=zone.key)
    starts = first.timestamp()
    later = repeat.later_windows(starts, starts + 3600)
    assert [datetime.fromtimestamp(start, zone).hour for start, end in later] == [9, 9]
    assert later[0][0] - starts == 7 * 86400 - 3600

    first = datetime(2026, 4, 3, 9, tzinfo=zone).timestamp()
    repeat = RepeatBooking(frequency="weekdays", count=3, timezone=zone.key)
    later = repeat.later_windows(first, first + 3600)
    assert [datetime.fromtimestamp(start, zone).weekday() for start, end in later] == [0, 1]


def test_repeat_reports_nonexistent_local_time():
    zone = ZoneInfo("Europe/London")
    first = datetime(2026, 3, 28, 1, 30, tzinfo=zone).timestamp()
    repeat = RepeatBooking(frequency="daily", count=2, timezone=zone.key)
    with pytest.raises(ValueError, match="does not exist"):
        repeat.later_windows(first, first + 3600)


def test_old_bookings_are_preserved_during_calendar_migration(tmp_path):
    path = tmp_path / "ops.duckdb"
    with duckdb.connect(str(path)) as db:
        db.execute("CREATE TABLE ops_bookings(id TEXT PRIMARY KEY,task_id TEXT,machine TEXT,resource TEXT,"
                   "starts DOUBLE,ends DOUBLE,state TEXT,node_id TEXT,claim_id BIGINT,lease_until DOUBLE,result TEXT)")
        db.execute("INSERT INTO ops_bookings VALUES ('old','task','device','cpu',1700,2800,'booked',NULL,NULL,NULL,NULL)")
    store = DuckDBStore(path)
    try:
        row = store.ops_bookings("task", now=1000)[0]
        assert row["id"] == "old" and row["series_id"] is None
    finally:
        store.close()


def test_series_is_atomic_and_calendar_displays_claims(ops_arena):
    arena, owner, task = ops_arena
    start = time.time() + 7200
    query = {"starts": start - 10800, "ends": start + 4 * 86400}
    assert arena.get("/api/ops/calendar").status_code == 401
    other = checked(owner.post("/api/rooms", json={"settings": {"reply_limit": 0}}), 201)["id"]
    checked(owner.put(f"/api/rooms/{other}/task", json={"title": "Existing reservation"}))
    checked(owner.post("/api/claim", json={"machine": "demo-b", "resource": "cpu", "holder": "other-worker",
                                          "task": "Existing machine claim", "hours": 1}))
    bases = {"machine": "demo-a", "resource": "gpu", "starts": start, "ends": start + 3600}
    conflict = checked(owner.post(f"/api/rooms/{other}/bookings", json=bases | {
        "starts": start + 86400, "ends": start + 90000,
    }), 201)["id"]
    body = bases | {"repeat": {"frequency": "daily", "count": 3, "timezone": "UTC"}}
    endpoint = f"/api/rooms/{task}/bookings"
    blocked = owner.post(endpoint, json=body)
    assert blocked.status_code == 409 and "Occurrence 2" in blocked.json()["detail"]
    snapshot = checked(owner.get("/api/ops/calendar", params=query))
    assert [item["id"] for item in snapshot["bookings"]] == [conflict]
    assert snapshot["claims"][0]["title"] == "Existing machine claim"
    checked(owner.delete(f"/api/rooms/{other}/bookings/{conflict}"))
    result = checked(owner.post(endpoint, json=body), 201)
    assert result["count"] == 3
    series = [item for item in checked(owner.get("/api/ops/calendar", params=query))["bookings"]
              if item["series_id"] == result["series_id"]]
    assert len(series) == 3 and all(item["task_id"] == task for item in series)
    assert owner.post("/api/claim", json={"machine": "demo-a", "resource": "gpu", "holder": "interloper",
                                         "task": "Overlaps reservations", "hours": 4}).status_code == 409
    assert checked(owner.delete(f"{endpoint}/{series[0]['id']}")) == {"cancelled": series[0]["id"]}
    assert checked(owner.delete(f"{endpoint}/{series[1]['id']}?scope=following"))["count"] == 2
    after = checked(owner.get("/api/ops/calendar", params=query))
    assert all(item["state"] == "cancelled" for item in after["bookings"] if item["task_id"] == task)


@pytest.fixture
def slow_tasks(page, ops_arena):
    """Tasks on a phone, while its page is held back. The page says late that there are machines and projects."""
    arena, owner, task = ops_arena
    page.context.add_cookies([{"name": "arena_session", "value": owner.cookies["arena_session"], "url": arena.url}])
    page.set_viewport_size({"width": 390, "height": 844})
    held = []
    page.route("**/loom?*", lambda route: held.append(route))
    page.goto(arena.url)
    with page.expect_request("**/loom?*"):
        go(page, "tasks")
    return lambda: held.pop().continue_()


@pytest.mark.e2e
@pytest.mark.critical
def test_tasks_menu_opened_while_loading_gets_its_items(page, slow_tasks):
    page.get_by_role("button", name="Tasks menu").click()
    menu = page.get_by_role("menu", name="Tasks menu")
    expect(menu).to_have_text("Loading...")
    slow_tasks()
    expect(menu.get_by_role("menuitemradio", name="All projects")).to_be_visible()
    expect(menu.get_by_text("Loading...")).to_have_count(0)
    menu.get_by_role("menuitem", name="Calendar").click()
    expect(page.frame_locator("#loomFrame").get_by_role("button", name="Book a machine")).to_be_enabled()


@pytest.mark.e2e
@pytest.mark.critical
@pytest.mark.parametrize("left", [False, True])
def test_new_task_pressed_while_loading_opens_when_ready(page, slow_tasks, left):
    page.get_by_role("button", name="New task").click()
    if left:  # somebody who went away gets no dialog later
        go(page, "chat")
    slow_tasks()
    frame = page.frame_locator("#loomFrame")
    if left:
        go(page, "tasks")
    expect(frame.locator(".card").first).to_be_visible()
    expect(frame.locator("#newTask")).to_be_visible(visible=not left)


@pytest.mark.e2e
@pytest.mark.critical
def test_mobile_calendar_books_and_cancels_recurring_slots(page, ops_arena):
    arena, owner, task = ops_arena
    page.context.add_cookies([{"name": "arena_session", "value": owner.cookies["arena_session"], "url": arena.url}])
    page.set_viewport_size({"width": 390, "height": 844})
    page.context.add_init_script("localStorage.setItem('tqa.mode', 'easy')")
    page.goto(arena.url)
    go(page, "tasks")
    frame = page.frame_locator("#loomFrame")
    page.get_by_role("button", name="Tasks menu").click()
    page.get_by_role("menuitem", name="Calendar").click()
    expect(page).to_have_url(arena.url + "/?view=tasks&section=calendar")
    page.reload()  # the address opens the calendar again
    expect(frame.get_by_role("button", name="Book a machine")).to_be_enabled()
    page.goto(arena.url + "/?task=" + task)
    frame.get_by_role("link", name="Calendar", exact=True).click()
    expect(frame.get_by_role("button", name="Agenda", exact=True)).to_have_attribute("aria-pressed", "true")
    page.goto(arena.url + "/ops/calendar?task=" + task)  # the same page on its own
    expect(page.get_by_role("button", name="Agenda", exact=True)).to_have_attribute("aria-pressed", "true")
    page.get_by_role("button", name="Book a machine").click()
    form = page.get_by_role("dialog", name="Book a machine")
    expect(form.get_by_role("combobox", name="Task", exact=True)).to_have_value(task)
    form.get_by_role("combobox", name="Machine", exact=True).select_option("demo-a")
    form.get_by_role("combobox", name="Resource", exact=True).select_option("cpu")
    date = page.evaluate("""() => {
        const d = new Date();
        d.setDate(d.getDate() + 2);
        return [d.getFullYear(),String(d.getMonth()+1).padStart(2,'0'),String(d.getDate()).padStart(2,'0')].join('-');
    }""")
    form.get_by_label("Starts", exact=True).fill(date + "T09:00")
    form.get_by_label("Ends", exact=True).fill(date + "T10:00")
    form.get_by_role("combobox", name="Repeat", exact=True).select_option("daily")
    form.get_by_label("How many times", exact=False).fill("3")
    form.get_by_role("button", name="Reserve", exact=True).click()
    expect(page.get_by_role("status")).to_have_text("3 bookings made.")
    entries = page.get_by_role("button", name="Booked deployment", exact=False)
    expect(entries).to_have_count(3)
    page.get_by_role("button", name="Day", exact=True).click()
    expect(entries).to_have_count(1)
    page.get_by_text("Options", exact=True).click()
    page.get_by_role("combobox", name="Resource", exact=True).select_option("gpu")
    expect(entries).to_have_count(0)
    page.get_by_role("combobox", name="Resource", exact=True).select_option("cpu")
    expect(entries).to_have_count(1)
    page.get_by_text("Options", exact=True).click()
    page.get_by_role("button", name="Next dates").click()
    entries.click()
    dialog = page.get_by_role("dialog", name="Booked deployment")
    expect(dialog.get_by_role("link", name="Open task")).to_have_attribute("href", "/?task=" + task)
    dialog.get_by_role("button", name="Cancel this and later").click()
    page.get_by_role("alertdialog", name="Cancel this and later bookings?").get_by_role("button", name="Cancel them").click()
    expect(page.get_by_role("status")).to_have_text("2 bookings cancelled.")
    expect(entries.first).to_contain_text("Cancelled")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


@pytest.mark.e2e
@pytest.mark.critical
def test_week_and_day_grids_position_a_booking_at_its_start_time(page, ops_arena):
    arena, owner, task = ops_arena
    page.context.add_cookies([{"name": "arena_session", "value": owner.cookies["arena_session"], "url": arena.url}])
    page.set_viewport_size({"width": 1280, "height": 820})
    page.goto(arena.url + "/ops/calendar?task=" + task)
    week = page.locator("#days[data-view=week]")
    expect(week.locator(".time-lane")).to_have_count(7)
    monday = page.evaluate("""() => {
        const d = new Date();
        d.setDate(d.getDate() + 7 - ((d.getDay()+6)%7));
        return [d.getFullYear(),String(d.getMonth()+1).padStart(2,'0'),String(d.getDate()).padStart(2,'0')].join('-');
    }""")
    page.get_by_text("Options", exact=True).click()
    page.get_by_label("Go to date").fill(monday)
    cell = week.locator('[data-focus-key="slot-0-18"]')
    expect(cell).to_be_enabled()
    cell.click()
    form = page.get_by_role("dialog", name="Book a machine")
    expect(form.get_by_label("Starts", exact=True)).to_have_value(monday + "T09:00")
    expect(form.get_by_label("Ends", exact=True)).to_have_value(monday + "T09:30")
    form.get_by_role("button", name="Reserve").click()
    expect(page.get_by_role("status")).to_have_text("Booked.")
    event = week.get_by_role("button", name="Booked deployment", exact=False)
    expect(event).to_be_visible()
    assert abs(event.bounding_box()["y"] - cell.bounding_box()["y"]) <= 3
    assert abs(event.bounding_box()["height"] - cell.bounding_box()["height"]) <= 3
    other = checked(owner.post("/api/rooms", json={"settings": {"reply_limit": 0}}), 201)["id"]
    checked(owner.put(f"/api/rooms/{other}/task", json={"title": "Parallel CPU work"}))
    start = page.evaluate("(day) => new Date(day + 'T09:00').getTime()/1000", monday)
    checked(owner.post(f"/api/rooms/{other}/bookings", json={
        "machine": "demo-a", "resource": "cpu", "starts": start, "ends": start + 1800,
    }), 201)
    page.get_by_role("button", name="Work week", exact=True).click()
    expect(page.locator("#days[data-view=workweek] .time-lane")).to_have_count(5)
    page.get_by_role("button", name="Day", exact=True).click()
    day = page.locator("#days[data-view=day]")
    expect(day.locator(".time-lane")).to_have_count(1)
    expect(day.get_by_role("button", name="Booked deployment", exact=False)).to_be_visible()
    parallel = day.get_by_role("button", name="Parallel CPU work", exact=False)
    expect(parallel).to_be_visible()
    first, second = sorted((parallel.bounding_box(), day.get_by_role("button", name="Booked deployment",
                            exact=False).bounding_box()), key=lambda rect: rect["x"])
    assert abs(first["y"] - second["y"]) <= 3
    assert first["x"] + first["width"] < second["x"]
