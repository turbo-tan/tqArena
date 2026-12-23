"""Pure UI helper contracts; these do not replace browser integration gates."""
from pathlib import Path
import subprocess
import re

ROOT = Path(__file__).resolve().parents[1]


def test_server_addresses_accept_common_paste_formats(tmp_path):
    html = (ROOT / 'static/index.html').read_text()
    helper = html[html.index('function engineAddress('):html.index('\n// "Connect a model"')]
    script = "const assert = require('node:assert/strict');\n" + helper + '''
for (const [input, expected] of [
  ['localhost:8086', 'http://localhost:8086/v1'],
  ['  http://localhost:8080/  ', 'http://localhost:8080/v1'],
  ['https://example.com/api/v1/', 'https://example.com/api/v1'],
  ['https://example.com/v1/chat/completions', 'https://example.com/v1'],
  ['https://example.com/v1/models', 'https://example.com/v1'],
  ['http://[::1]:8086', 'http://[::1]:8086/v1']
]) assert.equal(engineAddress(input), expected);
assert.equal(engineAddress('https://api.deepseek.com', false), 'https://api.deepseek.com');
for (const input of ['', 'ftp://example.com', 'https://user:password@example.com',
                     'https://example.com/v1?api_key=secret', 'https://example.com/#fragment'])
  assert.throws(() => engineAddress(input));
'''
    path = tmp_path / 'addresses.cjs'
    path.write_text(script)
    result = subprocess.run(['node', str(path)], text=True, capture_output=True, timeout=10)
    assert result.returncode == 0, result.stdout + result.stderr


PAGES = sorted((ROOT / 'static').glob('*.html'))
SHARED = sorted((ROOT / 'static/ui').glob('*.js'))


def test_every_icon_is_drawn_and_icon_buttons_keep_a_name():
    """Buttons name their icon; nothing guesses it from words or replaces the label (that turned chat titles into icons)."""
    drawn = set(re.findall(r'\[data-icon=([a-z0-9-]+)\]\{--icon', (ROOT / 'static/ui/ui.css').read_text()))
    assert len(drawn) > 40
    for path in PAGES + SHARED:
        text = path.read_text()
        used = set(re.findall(r'data-icon"?[=:]\s*"?([a-z0-9-]+)', text)) | set(re.findall(r"""\bicon: ?["']([a-z0-9-]+)["']""", text))
        used |= set(re.findall(r"""iconButton\(["']([a-z0-9-]+)["']""", text)) | set(re.findall(r"""dataset\.icon ?= ?["']([a-z0-9-]+)["']""", text))
        assert used <= drawn, f'{path.name}: no drawing for {sorted(used - drawn)}'
        assert 'iconifyActions' not in text
        for tag, attrs, label in re.findall(r'<(button|a)\b([^>]*\bdata-icon=[^>]*)>([^<$]*)</', text):
            assert label.strip() or 'aria-label=' in attrs, f'{path.name}: icon button without a name: {attrs}'


def test_menus_and_dialogs_use_the_shared_parts():
    for path in PAGES:
        text = path.read_text()
        if path.name == 'index.html':
            assert '<style' not in text[:text.index('<body')], 'page styles live in static/ui/chat.css and rooms.css'
            assert not re.search(r'(?<![\w.])(?:confirm|prompt|alert)\(', re.sub(r'ui\.confirm\(|async function \w+\(', '', text)), 'browser dialog left'
        assert '/static/ui/theme.css' in text and '/static/ui/ui.css' in text and '/static/ui/theme.js' in text, path.name


def test_complete_inline_javascript_is_valid(tmp_path):
    for page in PAGES:
        js = '\n'.join(re.findall(r'<script>(.*?)</script>', page.read_text(), re.S))
        path = tmp_path / 'arena.js'; path.write_text(js)
        result = subprocess.run(['node', '--check', str(path)], text=True, capture_output=True, timeout=10)
        assert result.returncode == 0, page.name + result.stderr
    for path in SHARED:
        result = subprocess.run(['node', '--check', str(path)], text=True, capture_output=True, timeout=10)
        assert result.returncode == 0, path.name + result.stderr
