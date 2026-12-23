import json
from pathlib import Path
from playwright.sync_api import sync_playwright
from conftest import compare_action
BASE='http://127.0.0.1:18088'
with sync_playwright() as pw:
 browser=pw.chromium.launch(args=['--disable-gpu','--disable-dev-shm-usage']);results=[]
 for mode,action in [('chat','pane'),('room','new'),('room','pane')]:
  context=browser.new_context(viewport={'width':390,'height':844});context.add_init_script("if (window === top) localStorage.setItem('tqa.mode','advanced')");page=context.new_page();errors=[]
  page.on('pageerror',lambda e:errors.append(str(e)))
  def cdn(route):
   asset=Path(__file__).parent/'vendor'/route.request.url.split('/')[-1]
   if asset.is_file():route.fulfill(path=asset)
   else:route.abort()
  page.route('https://cdnjs.cloudflare.com/**',cdn)
  page.goto(BASE,wait_until='domcontentloaded');page.wait_for_function("Boolean(localStorage.getItem('tqa.ui.v2'))",polling=100)
  if mode=='room':
   page.evaluate("document.querySelector('#roomMode').click()")
   page.wait_for_function("document.body.classList.contains('room-mode')",polling=100)
  before=page.evaluate("({count:panes.length,session:sessionId,active:activePaneId})")
  if mode=='room':
   page.locator('#sidebarToggle').click();page.locator('#workspaceChat').click()
  if action=='pane':
   compare_action(page,'#addPane')
  else:
   page.locator('#sidebarToggle').click();page.locator('#sidebarNew').click()
  after=page.evaluate("({count:panes.length,session:sessionId,active:activePaneId,last:panes.at(-1).paneId,room:document.body.classList.contains('room-mode'),storedRoom:localStorage.getItem('tqa.room.mode')})")
  okay=not after['room'] and (after['count']==before['count']+1 and after['active']==after['last'] if action=='pane' else after['session']!=before['session'])
  if okay:
   page.reload(wait_until='domcontentloaded');page.wait_for_function("Boolean(document.querySelector('#grid .pane'))",polling=100)
   okay=page.evaluate("!document.body.classList.contains('room-mode')") and page.evaluate('activePaneId')==after['active']
  results.append({'mode':mode,'action':action,'passed':okay,'errors':errors})
  context.close()
 print(json.dumps(results));browser.close()
 assert all(r['passed'] and not r['errors'] for r in results),results
