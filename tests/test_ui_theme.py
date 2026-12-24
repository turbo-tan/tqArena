"""The look in one place: contrast of every colour choice, no colour values elsewhere, and how static/ui is served."""
import re
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / 'static/ui'
THEME = (UI / 'theme.css').read_text()
COLOURS = ('blue', 'graphite', 'violet', 'ocean', 'eco', 'pink', 'christmas', 'classic', 'glass')


def rgb(value):
    return [int(value[i:i + 2], 16) for i in (1, 3, 5)]


def luminance(value):
    parts = [c / 255 for c in rgb(value)]
    parts = [c / 12.92 if c <= .03928 else ((c + .055) / 1.055) ** 2.4 for c in parts]
    return .2126 * parts[0] + .7152 * parts[1] + .0722 * parts[2]


def contrast(a, b):
    low, high = sorted((luminance(a), luminance(b)))
    return (high + .05) / (low + .05)


def mix(a, b, share):
    return '#' + ''.join(f'{round(x * share + y * (1 - share)):02x}' for x, y in zip(rgb(a), rgb(b)))


def tokens(mode, colour):
    """The values the browser would use: later rules win, as in the file."""
    values = {}
    for selectors, body in re.findall(r'([^{}]+)\{([^{}]*)\}', re.sub(r'/\*.*?\*/', '', THEME, flags=re.S)):
        for selector in selectors.split(','):
            selector = selector.strip()
            if not re.fullmatch(r':root(\[data-(theme|accent)=\w+\])*', selector):
                continue
            wanted = dict(re.findall(r'data-(theme|accent)=(\w+)', selector))
            if all({'theme': mode, 'accent': colour}[key] == value for key, value in wanted.items()):
                values.update(re.findall(r'--([\w-]+):([^;]+)', body))
    return values


@pytest.mark.parametrize('mode', ['light', 'dark'])
@pytest.mark.parametrize('colour', COLOURS)
def test_text_and_buttons_are_readable(mode, colour):
    t = tokens(mode, colour)
    share = int(re.search(r'var\(--accent\) (\d+)%', t['accent-soft'])[1]) / 100
    soft = mix(t['accent'], t['surface'], share)
    pairs = [(t['on-accent'], t['accent'], 4.5, 'main button'), (t['on-bad'], t['bad'], 4.5, 'danger button'),
             (t['accent'], soft, 4.5, 'chosen item'), (t['text'], soft, 4.5, 'text in a chosen item')]
    for ground in ('bg', 'surface', 'raised'):
        pairs += [(t[name], t[ground], 4.5, f'{name} on {ground}') for name in ('text', 'muted', 'good', 'warn', 'bad', 'accent')]
        pairs.append((t['control'], t[ground], 3, f'field border on {ground}'))
    pairs += [(t[f'person-{n}'], t['surface'], 4.5, f'person {n}') for n in range(1, 7)]
    for name in ('accent', *(f'person-{n}' for n in range(1, 7))):  # a message on the tasks page: 6 % of the colour of its writer
        ground = mix(t[name], t['surface'], .06)
        pairs += [(t[ink], ground, 4.5, f'{ink} in a message of {name}') for ink in (name, 'text', 'muted', 'accent')]
    weak = [f'{what}: {contrast(a, b):.2f}' for a, b, limit, what in pairs if contrast(a, b) < limit]
    assert not weak


def test_text_is_readable_on_the_brightest_part_of_the_page():
    t = tokens('dark', 'glass')
    spots = re.findall(r'#[0-9a-f]{6}', t['page'])
    assert len(spots) >= 3
    weak = [(name, spot, round(contrast(t[name], spot), 2)) for spot in spots for name in ('text', 'muted', 'accent')
            if contrast(t[name], spot) < 4.5]
    assert not weak


def test_every_page_shows_the_page_background():
    # The Notebook once had colours of its own: opening it looked like another program.
    assert 'body{background:var(--page)' in (UI / 'ui.css').read_text()
    for name in ('index', 'loom', 'notebook', 'benchmarks', 'calendar'):
        page = (ROOT / f'static/{name}.html').read_text()
        assert '/static/ui/theme.css' in page and '/static/ui/ui.css' in page and '/static/ui/theme.js' in page, name
        styles = ''.join(re.findall(r'<style>(.*?)</style>', page, re.S))
        assert not re.search(r'(?:^|[,}\s])body\{[^}]*background', styles), name


def test_every_colour_has_its_own_accent():
    for mode in ('light', 'dark'):
        assert len({tokens(mode, colour)['accent'] for colour in COLOURS}) == len(COLOURS)
    names = re.search(r'const COLOURS = \[(.*?)\];', (UI / 'theme.js').read_text(), re.S)[1]
    assert tuple(re.findall(r'\["(\w+)"', names)) == COLOURS


def test_a_colour_changes_the_whole_page():
    """Once only the accent changed: choosing another colour looked as if nothing had happened."""
    for mode in ('light', 'dark'):
        for part in ('bg', 'surface', 'raised', 'line'):
            assert len({tokens(mode, colour)[part] for colour in COLOURS}) == len(COLOURS), (mode, part)


def test_colour_values_only_in_the_theme():
    value = re.compile(r'(?<![\w&-])#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})\b|\brgba?\(')
    for path in UI.glob('*.css'):
        if path.name != 'theme.css':
            assert not value.findall(path.read_text()), path.name
    for path in (ROOT / 'static').glob('*.html'):
        styles = ''.join(re.findall(r'<style>(.*?)</style>', path.read_text().split('<body', 1)[0], re.S))
        assert not value.findall(styles), path.name


def test_important_is_rare_and_explained():
    for path in [*UI.glob('*.css'), ROOT / 'static/index.html']:
        lines = [line for line in path.read_text().splitlines() if '!important' in line]
        assert len(lines) <= 6, (path.name, lines)


def test_shared_files_are_served_with_their_type(arena):
    with httpx.Client(base_url=arena.url) as client:
        for path in UI.iterdir():
            reply = client.get('/static/ui/' + path.name)
            assert reply.status_code == 200, path.name
            assert reply.text == path.read_text()
            assert reply.headers['content-type'].startswith({'.css': 'text/css', '.js': 'application/javascript', '.svg': 'image/svg+xml'}[path.suffix])
        for name in ('missing.css', 'theme.txt', '..%2findex.html', '%2e%2e/index.html', '../../pyproject.toml', '.theme.css'):
            assert client.get('/static/ui/' + name).status_code == 404, name


def test_no_page_loads_anything_from_another_host():
    for path in [*(ROOT / 'static').glob('*.html'), *UI.iterdir()]:
        text = path.read_text()
        assert not re.findall(r'<(?:script|link|img|iframe)\b[^>]*(?:src|href)="(?:https?:)?//', text), path.name
        assert not re.findall(r'@import|url\(["\']?(?:https?:)?//', text), path.name


def test_the_wheel_takes_the_whole_static_folder():
    assert '"static" = "tq_arena/static"' in (ROOT / 'pyproject.toml').read_text()


def test_every_page_has_the_icon_and_it_is_the_one_of_the_readme():
    for path in (ROOT / 'static').glob('*.html'):
        assert '<link rel="icon" type="image/svg+xml" href="/static/ui/icon.svg">' in path.read_text(), path.name
    assert (UI / 'icon.svg').read_text() == (ROOT / 'docs/assets/tqarena-mark.svg').read_text()
