"""Pictures in the chat page: a request for one is noticed, a missing picture server is explained, the picture comes with its
actions, and only tqArena's own attachment links are shown. The picture server here is a fixture (a 2x2 PNG)."""
import base64
import json

from conftest import go
import pytest
from playwright.sync_api import expect

from test_regressions_e2e import finished
from tq_arena.image_gen import wants_code

pytestmark = [pytest.mark.e2e]

PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAFklEQVR4nGM8ISfHwMDAxMDAwMDAAAANBAEIfXHKZgAAAABJRU5ErkJggg==')
SHOW = """([url, size]) => new Promise(done => {
  const host = document.createElement('div'); document.body.append(host);
  toolBlock(host, {id: 'c1', name: 'generate_image', ms: 5,
                   result: JSON.stringify({images: [{url, size}], prompt: 'a red cube'})});
  const img = host.querySelector('figure.gen-image img'), a = host.querySelector('figure.gen-image a');
  if (!img) return done({img: false});
  const fin = () => done({img: true, w: img.naturalWidth, alt: img.alt, href: a.getAttribute('href'), dl: a.download});
  img.complete ? fin() : (img.onload = img.onerror = fin);
})"""


def test_generated_picture_shows_with_download(page):
    origin = '/'.join(page.url.split('/')[:3])
    up = page.request.post(origin + '/api/attachments', multipart={'file': {'name': 'x.png', 'mimeType': 'image/png', 'buffer': PNG}})
    assert up.ok, up.text()
    aid = up.json()['attachments'][0]['id']
    shown = page.evaluate(SHOW, [f'/api/attachments/{aid}?inline=1', '512x512'])
    assert shown['img'] and shown['w'] == 2 and shown['alt'] == 'a red cube'
    assert shown['href'] == f'/api/attachments/{aid}' and shown['dl'] == 'image-512x512.png'


@pytest.mark.parametrize('url', ['https://example.com/x.png', 'javascript:alert(1)', '/api/attachments/../config?inline=1'])
def test_other_links_are_not_shown(page, url):
    assert page.evaluate(SHOW, [url, '512x512']) == {'img': False}


ASKS = ['Draw a picture of a red fox in the snow.', 'draw me a cat', 'Please paint the sea at night', 'Can you make a logo for my bakery?',
        'Create an image of a robot reading a book', 'generate two photos of mountains', 'Picture of a lighthouse', 'I want a small watercolour painting of my town',
        'make me a poster, please', 'Hey, could you sketch a house?', 'Show me a picture of a whale']
NOT = ['Draw a conclusion from this text', 'draw a chart of sales per month', 'Draw a flowchart of the login', 'Draw a fox with three.js', 'make an SVG picture of a cat',
       'Create a Docker image for this app', 'build a disk image', 'write an image viewer in Go', 'make an image processing pipeline', 'Describe this picture',
       'What is in the photo?', 'Explain the painting Guernica', 'draw a comparison between A and B', 'create a photo gallery in HTML', 'Make a three.js scene of a drawing robot',
       'How do I draw attention to my shop?', 'plot a picture with matplotlib', 'hello', 'I like photos']


def test_requests_for_a_picture_are_recognised(page):
    found = page.evaluate('texts => texts.map(text => pictures.wanted(text))', ASKS + NOT)
    assert [a for a, yes in zip(ASKS + NOT, found) if yes] == ASKS
    assert not [a for a in ASKS if wants_code(a)]  # the server offers the tool for all of them


def test_page_and_server_agree_on_drawings_made_with_code(page):
    words = ['three.js', 'WebGL', 'svg', 'css', 'html5', 'p5.js', 'd3.js', 'babylon.js', 'pixi.js', 'javascript', '2d canvas', 'canvas api', 'glsl', 'a shader',
             'matplotlib', 'plotly', 'seaborn', 'mermaid', 'graphviz', 'tikz', 'in python', 'ascii art', 'oil', 'on canvas', 'a python (the snake)']
    texts = [f'Draw a picture of a cat, {word}' for word in words]
    assert page.evaluate('texts => texts.map(text => !pictures.wanted(text))', texts) == [wants_code(t) for t in texts]


def ask(page, text):
    page.locator('#prompt').fill(text)
    page.locator('#send').click()


@pytest.mark.parametrize('width', [1440, 390])
def test_without_a_picture_server_the_page_says_what_to_do(page, engine, width):
    page.set_viewport_size({'width': width, 'height': 844})
    ask(page, 'Draw a picture of a red fox')
    card = page.get_by_role('group', name='No picture server is connected')
    expect(card).to_contain_text('a tqLLM server with an image model')
    for name in ('Set up pictures', 'Draw it with code', 'Send as text', 'Close'):
        expect(card.get_by_role('button', name=name, exact=True)).to_be_in_viewport()
    expect(page.locator('#prompt')).to_have_value('Draw a picture of a red fox')  # nothing is lost
    assert not [r for r in engine.requests if r['path'].endswith('/chat/completions')]  # and nothing was sent
    page.keyboard.press('Escape')
    expect(card).to_have_count(0)
    expect(page.locator('#prompt')).to_be_focused()
    ask(page, 'Draw a picture of a red fox')
    card.get_by_role('button', name='Send as text').click(); finished(page)
    expect(page.locator('.msg.user .message-text')).to_have_text('Draw a picture of a red fox')
    assert 'generate_image' not in json.dumps(engine.requests[-1]['body'].get('tools') or [])


def test_draw_it_with_code_gives_a_drawing_in_the_preview(page, engine):
    page.set_viewport_size({'width': 1440, 'height': 900})
    ask(page, 'Draw a picture of a square')
    page.get_by_role('button', name='Draw it with code').click(); finished(page)
    expect(page.locator('.msg.user .message-text')).to_contain_text('Make it as a drawing in SVG')
    expect(page.locator('#mTitle')).to_have_text('Drawing')
    expect(page.frame_locator('#mFrame').locator('#square')).to_be_visible()


def test_set_up_pictures_then_draw_enlarge_and_make_another(page, arena, engine):
    ask(page, 'Draw a picture of a TOOL')
    page.get_by_role('button', name='Set up pictures').click()
    dialog = page.get_by_role('dialog', name='Set up pictures')
    expect(dialog).to_contain_text('tqserve --image-model FOLDER --port 8087')
    field = dialog.get_by_label('Server address')
    field.fill(engine.url)
    dialog.get_by_role('button', name='Use this server').click()
    expect(dialog.locator('#imgStat')).to_contain_text('has no image model')  # not saved: it cannot draw
    assert not arena.get('/api/config').json().get('image_server')
    engine.image_models = True
    dialog.get_by_role('button', name='Test', exact=True).click()
    expect(dialog.locator('#imgStat')).to_have_text('Ready to draw')
    dialog.get_by_role('button', name='Use this server').click()
    expect(dialog).to_have_count(0)
    expect(page.locator('.picture-card')).to_have_count(0)
    page.locator('#send').click(); finished(page)
    picture = page.locator('figure.gen-image')
    expect(picture).to_have_count(1)
    assert page.evaluate('panes[0].tools.includes("generate_image")') is False  # for this message only
    picture.get_by_role('button', name='Enlarge').click()
    large = page.get_by_role('dialog', name='Picture', exact=True)
    expect(large.locator('img')).to_be_visible()
    page.keyboard.press('Escape')
    expect(large).to_have_count(0)
    picture.get_by_role('button', name='Make another').click()
    expect(picture).to_have_count(2); finished(page)
    expect(page.locator('.msg.user .message-text').last).to_have_text('Draw a picture of a TOOL')
    page.reload()
    expect(page.locator('figure.gen-image')).to_have_count(2)
    go(page, 'addins')
    expect(page.locator('#pictureStatus')).to_have_text('Ready')


def test_a_picture_that_fails_says_why(page, arena, engine):
    engine.image_models = True
    cfg = arena.get('/api/config').json()
    assert arena.put('/api/config', {**cfg, 'image_server': engine.url}).status_code == 200
    page.reload()
    ask(page, 'Draw a picture of a TOOL NO_IMAGE_MODEL'); finished(page)
    problem = page.locator('.picture-call .error-box')
    expect(problem).to_contain_text('The picture was not made.')
    expect(problem).to_contain_text('has no image model')
    expect(problem.get_by_role('button', name='Try again')).to_be_visible()
    expect(problem.get_by_role('button', name='Set up pictures')).to_be_visible()


def test_a_model_without_tools_is_named(page, arena, engine):
    engine.image_models = True
    cfg = arena.get('/api/config').json()
    cfg['engines'][0]['capabilities'] = {'tools': False}
    assert arena.put('/api/config', {**cfg, 'image_server': engine.url}).status_code == 200
    page.reload()
    page.wait_for_function('panes[0]?.capabilities?.tools === false')
    ask(page, 'Draw a cat')
    expect(page.get_by_role('group', name='This model cannot ask for pictures')).to_be_visible()


def test_three_js_request_never_asks_for_a_picture_server(page, engine):
    ask(page, 'Draw a picture of a cube with three.js'); finished(page)
    expect(page.locator('.picture-card')).to_have_count(0)
