"""Opt-in functional release gate against an explicitly selected real engine.

No fixture, throughput assertion or publication payload is used in this test.
"""
import os
from pathlib import Path
import uuid

import httpx
import pytest
from playwright.sync_api import expect

pytestmark = [pytest.mark.e2e, pytest.mark.live]


def test_live_svg_generation_and_edit_use_real_engine(browser, tmp_path):
    url = os.environ.get('ARENA_LIVE_URL')
    if not url:
        pytest.skip('Explicit ARENA_LIVE_URL required for the real-engine release gate')
    config = httpx.get(url.rstrip('/') + '/api/config', timeout=10).json()
    eid = os.environ.get('ARENA_LIVE_ENGINE_ID')
    candidates = [e for e in config['engines'] if e.get('base_url') != 'mock' and 'fixture' not in e.get('id', '').lower()]
    engine = next((e for e in candidates if not eid or e['id'] == eid), None)
    assert engine is not None, 'Select a configured real engine, not a fixture'
    context = browser.new_context(viewport={'width': 1200, 'height': 900}, accept_downloads=True)
    context.add_init_script("try { localStorage.getItem('tqa.mode') || localStorage.setItem('tqa.mode', 'advanced') } catch (e) {}")  # uses parameters
    vendor = Path(__file__).resolve().parent / 'vendor'
    def cdn(route):
        path = vendor / route.request.url.rsplit('/', 1)[-1]
        if path.exists():
            route.fulfill(path=path)
        else:
            route.abort()
    context.route('https://cdnjs.cloudflare.com/**', cdn)
    page = context.new_page()
    try:
        page.goto(url)
        page.locator('.pane').first.wait_for()
        page.locator('#nseg [data-n="1"]').click()
        page.locator('.eng').first.select_option(engine['id'])
        if page.locator('#composerThink').is_enabled():
            page.locator('#composerThink').select_option('off')
        page.locator('.cfg').first.click()
        page.locator('#param-max_tokens').fill('512')
        page.locator('.pop .close').click()
        label = 'Live gate ' + uuid.uuid4().hex[:8]
        prompt = f'Output ONLY a complete SVG, no markdown, no explanation. Create a 100 by 100 SVG with xmlns, viewBox="0 0 100 100", a blue rect id="square" width="100" height="100", and a title containing {label}. No animation.'
        page.locator('#prompt').fill(prompt); page.locator('#send').click()
        expect(page.locator('.dot.run')).to_have_count(0, timeout=120000)
        expect(page.locator('.cbar button.html').last).to_be_visible(timeout=10000)
        page.locator('.cbar button.html').last.click()
        expect(page.frame_locator('#mFrame').locator('#square')).to_have_attribute('fill', 'blue')
        original = page.locator('#mCode').input_value()
        (tmp_path / 'generated.svg').write_text(original)
        page.locator('#mEdit').click()
        page.locator('#prompt').fill('Change ONLY square fill from blue to red. Preserve everything else. Output ONLY the complete SVG, no markdown, no explanation.')
        page.locator('#send').click()
        expect(page.locator('.dot.run')).to_have_count(0, timeout=120000)
        expect(page.frame_locator('#mFrame').locator('#square')).to_have_attribute('fill', 'red', timeout=10000)
        edited = page.locator('#mCode').input_value()
        (tmp_path / 'edited.svg').write_text(edited)
        assert edited != original
        page.reload()
        expect(page.locator('.msg.user')).to_have_count(2)
        expect(page.locator('.msg.asst')).to_have_count(2)
    finally:
        context.close()
