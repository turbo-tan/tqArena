"""Main-composer pasted-link attach: runs the real attachPastedLinks from static/index.html in node."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

PAGE = (Path(__file__).resolve().parents[1] / 'static' / 'index.html').read_text()
FN = re.search(r'^async function attachPastedLinks\(.*?^}\n', PAGE, re.S | re.M).group(0)

HARNESS = """
let draftAttachments = [], uploading = false, notices = [], posts = [];
const updateSending = () => {}, renderAttachments = () => {}, persist = () => {};
const notice = (m, err) => notices.push(m);
let fail = new Set();
let dismissedPastedLinks = new Set();
const api = async (path, opts) => {
  const url = JSON.parse(opts.body).url; posts.push([path, url]);
  if (fail.has(url)) throw new Error('Private network links are not supported');
  return {attachments: [{id: 'a' + posts.length, name: url, source_url: url}]};
};
%s
(async () => {
  const out = {};
  await attachPastedLinks('read https://a.com/x, and (https://b.com/y). again https://a.com/x https://c.com https://d.com');
  out.posted = posts.map(p => p[1]); out.path = posts[0][0]; out.draft = draftAttachments.length;
  posts = []; draftAttachments = [];
  await attachPastedLinks('/note https://a.com');
  out.slash = posts.length;
  draftAttachments = [{id: 'k', source_url: 'https://a.com'}];
  await attachPastedLinks('https://a.com again');
  out.dup = posts.length;
  draftAttachments = []; fail = new Set(['http://10.0.0.5/']); notices = [];
  await attachPastedLinks('http://10.0.0.5/ and https://ok.com');
  out.afterFail = draftAttachments.map(a => a.source_url);
  out.failNotice = notices.find(n => /Could not read/.test(n || ''));
  out.uploading = uploading;
  posts = []; draftAttachments = []; fail = new Set(); notices = [];
  await attachPastedLinks('wiki https://en.wikipedia.org/wiki/Foo_(bar) and (see https://x.com/a) and https://y.com/b).');
  out.parens = posts.map(p => p[1]);
  posts = []; draftAttachments = []; dismissedPastedLinks = new Set(['https://skip.com/x']);
  await attachPastedLinks('https://skip.com/x and https://keep.com/y');
  out.dismissed = posts.map(p => p[1]);
  console.log(JSON.stringify(out));
})();
"""


@pytest.fixture(scope='module')
def out():
    if not shutil.which('node'):
        pytest.skip('node not installed')
    proc = subprocess.run(['node', '-e', HARNESS % FN], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def test_attaches_at_most_three_distinct_links_with_punctuation_trimmed(out):
    assert out['posted'] == ['https://a.com/x', 'https://b.com/y', 'https://c.com']
    assert out['path'] == '/api/attachments/link' and out['draft'] == 3


def test_slash_commands_and_already_attached_links_are_skipped(out):
    assert out['slash'] == 0 and out['dup'] == 0


def test_a_failed_link_notifies_and_the_rest_still_attach(out):
    assert out['afterFail'] == ['https://ok.com']
    assert 'Sending without it' in out['failNotice']
    assert out['uploading'] is False


def test_parentheses_in_a_link_are_kept_only_when_balanced(out):
    assert out['parens'] == ['https://en.wikipedia.org/wiki/Foo_(bar)', 'https://x.com/a', 'https://y.com/b']


def test_dismissed_links_are_skipped_without_affecting_other_links(out):
    assert out['dismissed'] == ['https://keep.com/y']
