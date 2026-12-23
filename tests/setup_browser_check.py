"""Real transport setup UI gate for a bounded local development server."""
import json
from pathlib import Path
from playwright.sync_api import sync_playwright
BASE='http://127.0.0.1:18088'
with sync_playwright() as pw:
 browser=pw.chromium.launch(args=['--disable-gpu','--disable-dev-shm-usage'])
 context=browser.new_context(viewport={'width':390,'height':900})
 page=context.new_page();errors=[];chat_requests=[]
 page.on('pageerror',lambda e:errors.append(str(e)))
 page.on('websocket',lambda ws:chat_requests.append(ws.url) if ws.url.endswith('/api/chat/ws') else None)
 def cdn(route):
  f=Path(__file__).parent/'vendor'/route.request.url.split('/')[-1]
  if f.is_file():route.fulfill(path=f)
  else:route.abort()
 page.route('https://cdnjs.cloudflare.com/**',cdn)
 page.goto(BASE,wait_until='domcontentloaded');page.locator('#grid .pane').first.wait_for(state='attached')
 fixture_config=page.request.get(BASE+'/api/config').json();fixture_config['mcp_servers']=[]
 assert page.request.put(BASE+'/api/config',data=fixture_config).ok
 page.goto(BASE+'/?view=addins');page.evaluate("setupHelper.open()")
 page.locator('#aiSetup').wait_for(state='visible')
 assert not chat_requests,'Opening setup must not invoke a provider'
 for width in (320,390,768,1280):
  page.set_viewport_size({'width':width,'height':900})
  rects=page.locator('#aiSetup,#setupPrompt,#setupReview').evaluate_all('els=>els.map(e=>e.getBoundingClientRect().toJSON())')
  assert all(r['x']>=0 and r['right']<=width for r in rects),rects
 page.set_viewport_size({'width':390,'height':900})
 page.locator('#setupModel').select_option(label='Another model name...');page.get_by_label('Model name').fill('script:setup')
 page.locator('#setupPrompt').fill('Please add the example MCP plugin, disabled.')
 page.locator('#setupSend').click(force=True)
 page.wait_for_function("!document.querySelector('#setupApply').disabled",polling=100)
 assert 'not installed' in page.locator('#setupThread').inner_text()
 assert len(chat_requests)==1
 assert not page.request.get(BASE+'/api/config').json()['mcp_servers']
 assert page.locator('#setupCommandConsent').is_hidden()
 assert 'example.py' in page.locator('#setupReview').inner_text()
 page.locator('#setupApply').click(force=True)
 page.wait_for_function("document.querySelector('#setupStatus').textContent==='Settings saved'",polling=100)
 plugins=page.request.get(BASE+'/api/config').json()['mcp_servers']
 assert plugins[0]['id']=='setup-example' and plugins[0]['enabled'] is False
 page.locator('#setupClose').click(force=True)
 page.reload(wait_until='domcontentloaded');page.locator('#grid .pane').first.wait_for(state='attached')
 page.goto(BASE+'/?view=addins');page.evaluate("setupHelper.open()")
 page.wait_for_function("document.querySelector('#setupReview').textContent.includes('Applied')",polling=100)
 assert 'not installed' in page.locator('#setupThread').inner_text()
 assert len(chat_requests)==1,'Reload must not invoke the model'
 page.locator('#setupPrompt').fill('Explain the plugin')
 page.locator('#setupPrompt').dispatch_event('keydown',{'key':'Enter','ctrlKey':True,'isComposing':True})
 assert len(chat_requests)==1,'IME composition must not send'
 page.locator('#setupModel').select_option(label='Another model name...');page.get_by_label('Model name').fill('script:slow')
 page.locator('#setupPrompt').fill('A slow fixture reply');page.locator('#setupSend').click(force=True)
 page.wait_for_function("!document.querySelector('#setupStop').hidden && document.querySelector('#setupThread article:last-child .md').textContent.length>0",polling=100)
 page.locator('#setupStop').click(force=True)
 page.wait_for_function("document.querySelector('#setupStatus').textContent==='Stopped'",polling=100)
 assert page.locator('#setupPrompt').input_value()=='A slow fixture reply'
 page.keyboard.press('Escape')
 assert page.locator('#aiSetup').is_hidden()
 assert not errors,errors
 print(json.dumps({'layout':[320,390,768,1280],'no_call_on_open':True,'tool_loop':True,'review_apply':True,'disabled_plugin':True,'reload_history':True,'ime':True,'stop':True,'retry_prompt':True,'escape':True,'js_errors':errors}))
 browser.close()
