"""tqChat fixes from tqserve (tanllm f321aacac, 8dd4fbe42) ported to the Arena page: image prep before upload,
code-block Download, and nested fences in artifact extraction."""
import pytest
from playwright.sync_api import expect

pytestmark = [pytest.mark.e2e]

MAKE_IMAGE = """async ([w, h, type]) => {
  const c = document.createElement('canvas'); c.width = w; c.height = h;
  const g = c.getContext('2d'); g.fillStyle = '#3a7'; g.fillRect(0, 0, w, h);
  const blob = await new Promise(r => c.toBlob(r, type, 0.9));
  const f = await prepareImageFile(new File([blob], 'shot.' + type.split('/')[1], {type}));
  const b = await createImageBitmap(f);
  return {type: f.type, name: f.name, w: b.width, h: b.height, same: f.size === blob.size};
}"""


def test_webp_becomes_jpeg_and_large_images_shrink(page):
    webp = page.evaluate(MAKE_IMAGE, [800, 600, 'image/webp'])
    assert webp['type'] == 'image/jpeg' and webp['name'] == 'shot.jpg'
    assert (webp['w'], webp['h']) == (800, 600)
    big = page.evaluate(MAKE_IMAGE, [4096, 3072, 'image/png'])
    assert big['type'] == 'image/jpeg' and (big['w'], big['h']) == (2048, 1536)
    small = page.evaluate(MAKE_IMAGE, [640, 480, 'image/png'])
    assert small['type'] == 'image/png' and small['same']


def test_nested_fence_is_one_block_and_code_has_download(page):
    text = "````markdown\n```html\n<html></html>\n```\n````\n\n```html\n<!doctype html><p>x</p>\n```\n"
    found = page.evaluate("t => extractArtifact(t)", text)
    assert found['title'] == 'HTML preview' and found['src'].startswith('<!doctype html>')
    assert page.evaluate("t => extractArtifact(t)", "````markdown\n```html\n<html></html>\n```\n````\n") is None
    page.locator('#prompt').fill('SVG square')
    page.locator('#send').click()
    expect(page.locator('.pane .dot.run')).to_have_count(0, timeout=15000)
    expect(page.locator('.cbar button', has_text='Download').first).to_be_visible()
    assert page.evaluate("codeFileName('python')") == 'code.py'
