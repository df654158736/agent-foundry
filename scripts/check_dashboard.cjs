// Run on demand against a trusted preview. No business requests or writes.
const { chromium } = require(require.resolve('playwright', {
  paths:[__dirname,require('path').join(require('os').homedir(),'.local/share/agent-foundry/browser')]
}))
const assert = require('node:assert/strict')

async function audit(browser, width, url) {
  const page = await browser.newPage({viewport:{width,height:900}})
  page.setDefaultTimeout(12000)
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  const requests=[]
  page.on('request',r=>{if(r.url()!==url)requests.push(r.url())})
  await page.goto(url)
  const data = await page.evaluate(()=>published)
  await page.waitForSelector('.brief')
  const project = await page.inputValue('#hub select')
  const expected = data.tasks.filter(([meta]) => meta.split(' · ')[1] === project)
  assert.equal(await page.locator('#board details').count(),expected.length)
  const expired = data.scopes.filter(s => s.state === 'stale').length
  if(expired) assert.ok((await page.innerText('.brief')).includes(expired+' / '+data.scopes.length+' 份记录已过期'))
  if(process.env.PREVIEW_DIR) await page.screenshot({path:process.env.PREVIEW_DIR+'/decision-'+width+'.png'})
  if(await page.locator('#start').count()){
    await page.click('#start')
    const note = await page.inputValue('.plan textarea')
    assert.ok(note.includes(await page.innerText('.plan p')))
    assert.ok(note.includes('停止条件'))
  }
  for(const button of await page.locator('[data-jump]').all()){
    const id = await button.getAttribute('data-jump')
    await button.click()
    const row = data.tasks.find(([meta]) => meta.startsWith(id+' · '))
    assert.equal(await page.innerText('details[open] summary small:first-child'),'#'+id)
    assert.ok((await page.innerText('details[open]')).includes(row[2]))
    await page.selectOption('#hub select',project)
  }
  const menu = page.locator('.rail a')
  const labels = await menu.allTextContents()
  assert.equal(labels.length,9)
  for(let i=0;i<8;i++){
    await page.click('.rail a[href="#'+i+'"]')
    await page.waitForSelector('.active[href="#'+i+'"]')
    if(i===7) {
      const text=await page.innerText('article')
      assert.ok(text.includes(data.asOf))
      for(const s of data.scopes)assert.ok(text.includes(s.scope))
    }
    else assert.match(await page.innerText('article'),/历史资料/)
    assert.deepEqual(await menu.allTextContents(),labels)
    assert.ok(await page.evaluate(()=>document.body.scrollWidth<=innerWidth))
  }
  await page.click('.rail a[href="#home"]')
  await page.waitForSelector('.brief')
  assert.deepEqual(errors,[])
  assert.deepEqual(requests,[])
  console.log({width,menus:labels.length,expired,groups:expected.length})
  await page.close()
}

async function main(){
  const browser=await chromium.launch({args:['--no-proxy-server']})
  try {
    for(const width of [1350,375]) await audit(browser,width,process.argv[2])
  } finally { await browser.close() }
}
main().catch(error=>{console.error(error);process.exitCode=1})
