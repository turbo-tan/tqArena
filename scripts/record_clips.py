#!/usr/bin/env python3
"""Record the short usage clips of docs/clips with real answers from your own model server.

    uv run --group test python scripts/record_clips.py --engine http://127.0.0.1:8080/v1 --name "My model"
    uv run --group test python scripts/record_clips.py --only room           # one of them again
    uv run --group test python scripts/record_clips.py --only compare --second http://127.0.0.1:8081/v1   # with two models

It starts a tqArena of its own on a free port, with a new data folder and made-up demo content, and removes both at the end,
so your chats and settings are never in a picture. It needs ffmpeg with libx264 and libwebp_anim, and the Chromium of Playwright.

Each clip gives NAME.mp4 (H.264, no sound), NAME.webp (a small looping preview) and NAME.jpg (one still picture).
The pointer is drawn afterwards from the recorded mouse positions. Waiting for a model is shortened, and the clip then says how much.
"""
import argparse
import bisect
import io
import json
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager

import httpx
from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SIZE = (1280, 800)
FPS = 25
MAX_MP4, MAX_PREVIEW = 4_000_000, 2_500_000
GARDEN = {
    'planting-plan.md': """# Planting plan, Elm Street community garden

## March
- Sow tomatoes and peppers indoors, on the windowsill of the club room.
- Repair the fence next to bed 4.

## April
- Bed 1: peas and spinach. Bed 2: carrots and radishes.
- Bed 3: potatoes, after the 15th.
- Water barrel: connect it again when the night frost is over.

## May
- Tomatoes and peppers move outside after the 12th.
- Open garden day on Saturday the 23rd, with tea and cake.
""",
    'budget.csv': 'item,month,cost\nSeeds,March,38\nFence boards,March,64\nSeed potatoes,April,22\nCompost,April,45\nTea and cake,May,30\n',
    'helpers.md': '# Helpers\n\n- Watering, Monday: Mia\n- Watering, Thursday: Tom\n- Compost: Priya\n',
}

# Made-up sessions of coding apps in that folder: (app, days ago, what was said)
SESSIONS = (
    ('claude', 1, ('Make a watering rota for May from helpers.md.',
                   'Here is the rota for May:\n\n| Day | Who |\n|---|---|\n| Monday | Mia |\n| Thursday | Tom |\n\nPriya looks after the compost. **Still open:** nobody waters at the weekend.')),
    ('codex', 2, ('Add up the costs in budget.csv for each month', 'March 102, April 67, May 30. Together 199.')),
    ('claude', 4, ('Write the invitation for the open garden day', 'Come and see the garden on Saturday 23 May. There is tea and cake.')),
    ('codex', 6, ('Check the dates in planting-plan.md', 'All dates fit together.')),
    ('claude', 9, ('Turn the helper list into a table', 'The table is in helpers.md.')),
)


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


class Demo:
    """A tqArena with its own data, connected to the real model server."""

    def __init__(self, options):
        self.options = options
        self.base = Path(tempfile.mkdtemp(prefix='tqarena-clips-'))
        self.garden = Path(tempfile.gettempdir()) / 'garden-club'  # the folder dialog shows this path
        self.garden.mkdir()  # an existing folder of that name is somebody else's
        for name, text in GARDEN.items():
            (self.garden / name).write_text(text)
        self.url = f'http://127.0.0.1:{free_port()}'
        (self.base / 'home').mkdir()
        self.old_sessions(self.base / 'home')
        env = {**os.environ, 'PYTHONPATH': str(ROOT), 'PYTHONDONTWRITEBYTECODE': '1', 'HOME': str(self.base / 'home'),
               'TQ_ARENA_DATA_DIR': str(self.base / 'data'), 'TQ_ARENA_WORKSPACES': str(self.garden)}
        self.log = open(self.base / 'server.log', 'w')
        self.process = subprocess.Popen([sys.executable, '-m', 'tq_arena.server', '--port', self.url.rsplit(':', 1)[1]],
                                        cwd=ROOT, env=env, stdout=self.log, stderr=subprocess.STDOUT)
        self.http = httpx.Client(base_url=self.url, headers={'Origin': self.url}, timeout=20, trust_env=False)
        for _ in range(60):
            try:
                self.http.get('/api/config').raise_for_status()
                break
            except httpx.TransportError:
                time.sleep(.5)
        self.fill()

    def old_sessions(self, home):
        """Files as Claude Code and Codex leave them, in the home folder of the demo."""
        threads = []
        for number, (app, days, said) in enumerate(SESSIONS):
            file = home / (f'.claude/projects/garden/session-{number}.jsonl' if app == 'claude' else f'.codex/sessions/session-{number}.jsonl')
            file.parent.mkdir(parents=True, exist_ok=True)
            turns = list(zip(('user', 'assistant'), said))
            if app == 'claude':
                lines = [{'type': role, 'cwd': str(self.garden), 'message': {'role': role, 'content': text}} for role, text in turns]
            else:
                lines = [{'type': 'response_item', 'payload': {'type': 'message', 'role': role, 'content': [{'type': 'output_text' if role == 'assistant' else 'input_text', 'text': text}]}} for role, text in turns]
                threads.append((f'session-{number}', str(file), str(self.garden), said[0], said[0], int(time.time() - days * 86400), 0, 'cli'))
            file.write_text('\n'.join(map(json.dumps, lines)) + '\n')
            os.utime(file, (time.time() - days * 86400,) * 2)
        db = sqlite3.connect(home / '.codex' / 'state_5.sqlite')
        db.execute('CREATE TABLE threads (id, rollout_path, cwd, title, first_user_message, updated_at, archived, source)')
        db.executemany('INSERT INTO threads VALUES (?,?,?,?,?,?,?,?)', threads)
        db.commit()
        db.close()

    def send(self, method, path, value):
        answer = self.http.request(method, path, json=value)
        answer.raise_for_status()
        return answer.json()

    def fill(self):
        config = self.http.get('/api/config').json()
        config['engines'] = [{'id': 'local', 'name': self.options.name, 'kind': self.options.kind, 'base_url': self.options.engine,
                              'model': self.options.model, 'api_key': ''}]
        if self.options.second:
            config['engines'].append({**config['engines'][0], 'id': 'second', 'base_url': self.options.second, 'name': self.options.second_name, 'model': self.options.second_model})
        self.send('PUT', '/api/config', config)
        for name, system in (('Short answers', 'Answer in at most three short sentences, as plain text.'),
                             ('Friendly guide', 'Answer warmly in at most four short bullet points. End with one practical tip.')):
            self.send('POST', '/api/profiles', {'engine': 'local', 'model': self.options.model, 'name': name, 'params': {'system': system}})

    def close(self):
        self.http.close()
        self.process.terminate()
        self.process.wait(20)
        self.log.close()
        shutil.rmtree(self.garden)
        shutil.rmtree(self.base)


class Recorder:
    """One clip: the pictures of the page, where the mouse was, and which parts are shortened."""

    def __init__(self, page):
        self.page, self.frames, self.mouse, self.clicks, self.cuts = page, [], [], [], []
        self.at = (SIZE[0] * .62, SIZE[1] * .55)
        self.poster = None

    def start(self):
        self.page.mouse.move(*self.at)
        self.page.screencast.start(on_frame=self._frame, quality=95, size={'width': SIZE[0], 'height': SIZE[1]})
        self.page.wait_for_timeout(300)
        self.begin = time.time()
        self.mouse.append((self.begin, *self.at))

    def _frame(self, frame):
        self.frames.append((frame['timestamp'] / 1000, frame['data']))

    def stop(self):
        self.end = time.time()
        self.page.wait_for_timeout(200)
        self.page.screencast.stop()

    def rest(self, seconds):
        self.page.wait_for_timeout(seconds * 1000)

    def point(self, target, dx=.5, dy=.5, seconds=.45):
        """Move the mouse like a hand does: slow, fast, slow."""
        target.scroll_into_view_if_needed()
        box = target.bounding_box()
        to = (box['x'] + box['width'] * dx, box['y'] + box['height'] * dy)
        start, began = self.at, time.time()
        self.mouse.append((began, *start))
        while (part := (time.time() - began) / seconds) < 1:
            part = part * part * (3 - 2 * part)
            self.at = tuple(a + (b - a) * part for a, b in zip(start, to))
            self.page.mouse.move(*self.at)
            self.mouse.append((time.time(), *self.at))
            self.page.wait_for_timeout(15)
        self.at = to
        self.page.mouse.move(*to)
        self.mouse.append((time.time(), *to))

    def click(self, target, **where):
        self.point(target, **where)
        self.rest(.12)
        self.clicks.append(time.time())
        self.page.mouse.click(*self.at)
        self.rest(.3)

    def send(self, button, away):
        """Press Send, then take the mouse to a quiet place: the button becomes Stop, with its hint."""
        self.click(button)
        self.point(away, dx=.94, dy=.45)

    def choose(self, target, **option):
        """A native list: headless browsers do not draw its popup, so only the new choice is seen."""
        self.click(target)
        target.select_option(**option)
        self.page.keyboard.press('Escape') if target.evaluate('node => node.matches(":open")') else None
        self.rest(.4)

    def type(self, target, text):
        self.click(target, dx=.3)
        target.press_sequentially(text, delay=22)
        self.rest(.25)

    @contextmanager
    def shortened(self, seconds):
        """What happens in here takes at most this long in the clip."""
        began = time.time()
        yield
        self.cuts.append((began, time.time(), seconds))

    def still(self):
        self.poster = time.time()

    # From here on: after the recording.
    @staticmethod
    def faster(began, ended, most):
        """How much faster a wait is played. A little too long is left as it was."""
        return (ended - began) / most if ended - began > 1.5 * most else 1

    def timeline(self):
        """(moment in the recording, how much faster) for each picture of the clip."""
        parts, at = [], self.begin
        for began, ended, most in self.cuts:
            parts += [(at, began, 1), (began, ended, self.faster(began, ended, most))]
            at = ended
        result = []
        for began, ended, faster in [*parts, (at, self.end, 1)]:
            step, moment = faster / FPS, began
            while moment < ended:
                result.append((moment, faster))
                moment += step
        return result

    def picture(self, moment, faster=1):
        index = max(0, bisect.bisect_right(self.frames, moment, key=lambda frame: frame[0]) - 1)
        if getattr(self, '_last', (None,))[0] != index:
            self._last = (index, Image.open(io.BytesIO(self.frames[index][1])).convert('RGB'))
        image = self._last[1].copy()
        after = bisect.bisect_right(self.mouse, moment, key=lambda sample: sample[0])
        x, y = self.mouse[max(0, after - 1)][1:]
        if 0 < after < len(self.mouse):
            (t0, x0, y0), (t1, x1, y1) = self.mouse[after - 1], self.mouse[after]
            part = (moment - t0) / (t1 - t0) if t1 > t0 else 1
            x, y = x0 + (x1 - x0) * part, y0 + (y1 - y0) * part
        for clicked in self.clicks:
            if 0 <= moment - clicked < .35:
                ring(image, x, y, (moment - clicked) / .35)
        image.paste(POINTER, (round(x) - 2, round(y) - 2), POINTER)
        if faster > 1:
            caption(image, f'Waiting time at {faster:.1f}x speed' if faster < 10 else f'Waiting time at {faster:.0f}x speed')
        return image

    def save(self, name, folder):
        timeline = self.timeline()
        video = folder / f'{name}.mp4'
        command = ['ffmpeg', '-y', '-loglevel', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{SIZE[0]}x{SIZE[1]}', '-r', str(FPS), '-i', '-',
                   '-an', '-c:v', 'libx264', '-preset', 'slow', '-crf', '20', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(video)]
        encoder = subprocess.Popen(command, stdin=subprocess.PIPE)
        for moment, faster in timeline:
            encoder.stdin.write(self.picture(moment, faster).tobytes())
        encoder.stdin.close()
        if encoder.wait():
            raise SystemExit('ffmpeg could not write ' + str(video))
        preview = folder / f'{name}.webp'
        for width, rate, quality in ((800, 10, 70), (720, 8, 60), (640, 6, 50)):
            subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-i', str(video), '-vf', f'fps={rate},scale={width}:-2:flags=lanczos', '-c:v', 'libwebp_anim',
                            '-quality', str(quality), '-compression_level', '6', '-loop', '0', '-an', str(preview)], check=True)
            if preview.stat().st_size < MAX_PREVIEW:
                break
        self.picture(self.poster or timeline[-1][0]).save(folder / f'{name}.jpg', quality=88, optimize=True)
        for file, most in ((video, MAX_MP4), (preview, MAX_PREVIEW)):
            if file.stat().st_size > most:
                raise SystemExit(f'{file.name} is too large: {file.stat().st_size} bytes')
        print(f'{name}: {len(timeline) / FPS:.1f} s, mp4 {video.stat().st_size // 1024} KB, preview {preview.stat().st_size // 1024} KB, '
              + (', '.join(f'{b - a:.1f} s of waiting at {self.faster(a, b, s):.1f}x' for a, b, s in self.cuts) or 'nothing shortened'))


def _pointer():
    big = Image.new('RGBA', (30 * 4, 38 * 4))
    shape = [(x * 4 + 8, y * 4 + 8) for x, y in ((0, 0), (0, 25), (6, 19.5), (10.2, 29), (14.6, 27), (10.4, 17.8), (18.6, 17.8))]
    draw = ImageDraw.Draw(big)
    draw.polygon(shape, fill=(20, 24, 32, 255))
    draw.line([*shape, shape[0], shape[1]], fill=(255, 255, 255, 255), width=7, joint='curve')
    return big.resize((30, 38), Image.LANCZOS)


POINTER = _pointer()


def ring(image, x, y, part):
    layer = Image.new('RGBA', (240, 240))
    radius = (8 + 18 * part) * 4
    ImageDraw.Draw(layer).ellipse((120 - radius, 120 - radius, 120 + radius, 120 + radius), outline=(36, 88, 211, round(230 * (1 - part))), width=12)
    layer = layer.resize((60, 60), Image.LANCZOS)
    image.paste(layer, (round(x) - 30, round(y) - 30), layer)


def caption(image, text):
    font = ImageFont.load_default(15)
    width = round(font.getlength(text)) + 28
    left, top = (264 - width) // 2, 600  # the empty part of the sidebar, so that nothing is covered
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((left, top, left + width, top + 30), 15, fill=(26, 31, 41))
    draw.text((left + 14, top + 15), text, font=font, fill=(255, 255, 255), anchor='lm')


# The clips. Each one is one idea, played like a person would do it.
WAIT = 180_000


def answered(page, count):
    expect(page.locator('.msg.asst')).to_have_count(count, timeout=WAIT)
    expect(page.locator('#stop')).to_be_hidden(timeout=WAIT)


def chat(page, rec, demo):
    page.goto(demo.url)
    expect(page.locator('#toolMenuToggle')).to_be_enabled()
    rec.start()
    rec.rest(.6)
    rec.click(page.locator('#toolMenuToggle'))
    rec.rest(.5)
    rec.click(page.locator('#toolMenu .attach-workspace'))
    expect(page.locator('#wsPathInput')).to_have_value(str(demo.garden))
    rec.rest(1)
    rec.click(page.locator('#wsPickerApply'))
    expect(page.locator('#workspaceChips')).to_contain_text('garden-club')
    rec.type(page.locator('#prompt'), 'What do we plant in April, and what will it cost? See planting-plan.md and budget.csv.')
    rec.send(page.locator('#send'), page.locator('#main'))
    with rec.shortened(5):
        answered(page, 1)
    rec.still()
    rec.rest(4)


def old_sessions(page, rec, demo):
    page.goto(demo.url)
    expect(page.locator('#toolMenuToggle')).to_be_enabled()
    page.locator('#toolMenuToggle').click()
    page.locator('#toolMenu .attach-workspace').click()
    expect(page.locator('#wsPathInput')).to_have_value(str(demo.garden))
    page.locator('#wsPickerApply').click()
    expect(page.locator('#workspaceChips')).to_contain_text('garden-club')
    box = page.locator('#oldSessions')
    rec.start()
    rec.rest(.8)
    rec.click(page.locator('#toolMenuToggle'))
    rec.rest(.6)
    rec.click(page.locator('#toolMenu .old-sessions'))
    expect(box.locator('.session-row')).to_have_count(len(SESSIONS))
    rec.rest(1.8)
    rec.type(box.get_by_role('searchbox'), 'rota')
    expect(box.locator('.session-row')).to_have_count(1)
    rec.click(box.locator('.session-row'), dx=.3)
    expect(box.locator('article')).to_have_count(2)
    rec.point(box.locator('article.assistant'), dx=.6)
    rec.still()
    rec.rest(3)
    rec.click(box.get_by_role('button', name='Continue here'))
    expect(box).to_have_count(0)
    rec.rest(1)
    rec.type(page.locator('#prompt'), 'Who could water at the weekend? Look in helpers.md and answer in two sentences.')
    rec.send(page.locator('#send'), page.locator('#main'))
    with rec.shortened(4):
        answered(page, 2)
    rec.rest(4)


def compare(page, rec, demo):
    second = demo.options.second
    page.goto(demo.url)
    expect(page.locator('#toolMenuToggle')).to_be_enabled()
    page.locator('#composerModel').click()
    page.locator('#quickBrowse').click()
    expect(page.locator('#modelPickerApply')).to_be_enabled()
    page.locator('#modelPickerApply').click()  # the window then shows the name of the model
    rec.start()
    rec.rest(.3)
    rec.click(page.locator('#compareToggle'))
    rec.rest(.2)
    rec.click(page.locator('#quickCompare'))
    rec.rest(.3)
    if second:
        rec.choose(page.locator('#modelPickerConnection'), label=demo.options.second_name)
        expect(page.locator('#modelPickerApply')).to_be_enabled()
    rec.click(page.locator('#modelPickerApply'))
    expect(page.locator('.pane')).to_have_count(2)
    rec.type(page.locator('#prompt'), 'How do I get limescale out of my kettle? Answer in a few short steps.')
    rec.send(page.locator('#send'), page.locator('#main'))
    with rec.shortened(5):
        answered(page, 2)
    rec.still()
    rec.rest(5)


def smart_compare(page, rec, demo):
    page.goto(demo.url + '/?view=smart-compare')
    expect(page.locator('#blindStart')).to_be_enabled()
    rec.start()
    rec.rest(.8)
    rec.type(page.locator('#blindPrompt'), 'How do I keep basil alive on a windowsill?')
    rec.click(page.locator('#blindStart'))
    with rec.shortened(2.5):
        expect(page.locator('#blindBallot')).to_be_visible(timeout=WAIT)
    rec.point(page.locator('#blindAnswerA'), dy=.3)
    rec.rest(1.8)
    rec.point(page.locator('#blindAnswerB'), dy=.3)
    rec.rest(1.8)
    rec.click(page.locator('[data-vote=B]'))
    expect(page.locator('#blindMetaB')).to_be_visible()
    rec.point(page.locator('#blindMetaB'), dx=.3)
    rec.still()
    rec.rest(3)


def room(page, rec, demo):
    members = []
    for name, role, system in (('Planner', 'makes the plan', 'You plan days out for families. Answer with at most three short bullet points.'),
                               ('Critic', 'looks for problems', 'You look for what could go wrong in a plan. Name one problem and one better idea, in at most three short sentences.')):
        profile = demo.send('POST', '/api/profiles', {'engine': 'local', 'model': demo.options.model, 'name': name, 'params': {'system': system}})
        members.append({'slug': name.lower(), 'profile_id': profile['id'], 'role': role})
    made = demo.send('POST', '/api/rooms', {'settings': {'speakers': 1, 'reply_limit': 0}})
    demo.send('PATCH', f"/api/rooms/{made['id']}", {'title': 'Rainy Saturday'})
    for member in members:
        demo.send('POST', f"/api/rooms/{made['id']}/participants", member)
    page.goto(f"{demo.url}/?room={made['id']}")
    expect(page.locator('#roomMembers')).to_contain_text('@critic')
    box, replies = page.locator('#roomPrompt'), page.locator('.room-message[data-kind=model]')
    rec.start()
    rec.rest(1)
    for count, (name, text) in enumerate((('planner', 'Plan a rainy Saturday afternoon with two kids.'), ('critic', 'What would you change?')), 1):
        rec.type(box, '@' + name[0])
        rec.rest(.5)
        rec.click(page.locator('#roomSuggest [role=option]').filter(has_text=name).first, dx=.2)
        box.press_sequentially(text, delay=22)
        rec.send(page.locator('#roomSend'), page.locator('#main'))
        with rec.shortened(3.5):
            expect(replies).to_have_count(count, timeout=WAIT)
            expect(page.locator('#roomStatus')).to_have_text('Ready', timeout=WAIT)
        rec.rest(1.6)
    rec.still()
    rec.rest(2.5)


def scene(page, rec, demo):
    page.goto(demo.url)
    expect(page.locator('#toolMenuToggle')).to_be_enabled()
    rec.start()
    rec.rest(.5)
    rec.type(page.locator('#prompt'), 'Make a three.js scene: a sailboat with a white sail on gentle blue waves, on a sunny day.')
    rec.send(page.locator('#send'), page.locator('#main'))
    with rec.shortened(5):
        answered(page, 1)
        expect(page.locator('#previewStatus')).to_have_text('Running', timeout=30_000)
    expect(page.locator('#previewError')).to_be_hidden()
    rec.point(page.locator('#mFrame'), dx=.7, dy=.8)
    rec.rest(4)
    rec.still()
    rec.rest(4)


def notebook(page, rec, demo):
    page.goto(demo.url + '/notebook')
    page.get_by_role('link', name='Demo: sales by region').click()
    expect(page.locator('#runAll')).to_be_enabled()
    rec.start()
    rec.rest(.8)
    rec.click(page.locator('#runAll'))
    with rec.shortened(2):
        expect(page.locator('#notice')).to_have_text('All cells ran.', timeout=WAIT)
    rec.point(page.locator('.cell').nth(3).locator('.outputs img'), dx=.8)
    rec.rest(1.2)
    rec.click(page.locator('.add-row [data-add=code]'))
    cell = page.locator('.cell').last
    rec.click(cell.get_by_role('button', name='Ask', exact=True))
    rec.type(cell.get_by_label('Change this cell or explain it'), 'Draw the share of each region in the total revenue as a pie chart, with percentages.')
    rec.click(cell.get_by_role('button', name='Write it'))
    use = page.locator('.proposal').get_by_role('button', name='Use and run')
    with rec.shortened(3):
        expect(use).to_be_visible(timeout=WAIT)
    use.scroll_into_view_if_needed()
    rec.rest(2)
    rec.click(use)
    with rec.shortened(2):
        expect(cell.locator('.outputs img')).to_be_visible(timeout=WAIT)
    rec.point(cell.locator('.outputs img'), dx=.9)
    rec.still()
    rec.rest(4)


CLIPS = {'chat-with-a-folder': chat, 'old-sessions': old_sessions, 'compare': compare, 'smart-compare': smart_compare, 'room': room, '3d-scene': scene, 'notebook': notebook}


def main():
    options = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    options.add_argument('--engine', default='http://127.0.0.1:8080/v1', help='address of a running model server')
    options.add_argument('--name', default='Local model', help='name of the connection in the clips')
    options.add_argument('--model', default='', help='model name on that server')
    options.add_argument('--kind', default='tqllm', help='kind of the connection, as in the settings')
    options.add_argument('--second', default='', help='address of a second model server, for the clip with two windows')
    options.add_argument('--second-name', default='Second model')
    options.add_argument('--second-model', default='')
    options.add_argument('--only', nargs='+', choices=CLIPS, default=list(CLIPS))
    options.add_argument('--out', type=Path, default=ROOT / 'docs' / 'clips')
    options = options.parse_args()
    options.out.mkdir(parents=True, exist_ok=True)
    demo = Demo(options)
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(args=['--enable-gpu', '--use-angle=gl-egl', '--ignore-gpu-blocklist'])
            for name in options.only:
                context = browser.new_context(viewport={'width': SIZE[0], 'height': SIZE[1]}, color_scheme='light', locale='en-GB')
                context.add_init_script("""if (top === window && !localStorage['tqa.ui.v2']) {
                    localStorage['tqa.extras'] = '["blind"]';
                    localStorage['tqa.ui.v2'] = JSON.stringify({themeVersion: 1, theme: 'light'});
                }""")
                page, problems = context.new_page(), []
                page.on('pageerror', lambda error: problems.append(str(error)))
                recorder = Recorder(page)
                CLIPS[name](page, recorder, demo)
                recorder.stop()
                context.close()
                if problems:
                    raise SystemExit(f'{name}: the page had an error: {problems}')
                recorder.save(name, options.out)
            browser.close()
    finally:
        demo.close()


if __name__ == '__main__':
    main()
