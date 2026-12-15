// Run against the local server with a temporary workspace and a synthetic CSV.
import assert from 'node:assert/strict'
import {readFile} from 'node:fs/promises'
import {chromium} from 'playwright-core'

const browser = await chromium.launch({channel: 'chrome'})
try {
  for (const width of [320, 1280]) {
    const page = await browser.newPage({viewport: {width, height: 820}})
    page.setDefaultTimeout(5000)
    await page.goto('http://127.0.0.1:' + (Number(process.argv[2]) || 8765) + '/')
    await page.waitForSelector('#pills button')
    const tile = action => page.locator('[data-a="' + action + '"]')
    const upload = async () => {
      await page.setInputFiles('#pick', {name: 'orders.csv', mimeType: 'text/csv',
        buffer: Buffer.from('account,note\n001,Étage\n')})
      await tile('csv_to_json').click()
    }
    const run = () => page.click('#form .go')
    const saved = page.locator('#downloads a')
    await upload()
    await run()
    const url = await page.locator('#out a').getAttribute('href')
    assert.equal(await saved.count(), 0)
    await tile('clean_csv').click()
    assert.equal(await saved.count(), 1)
    assert.equal(await saved.getAttribute('href'), url)
    const [download] = await Promise.all([page.waitForEvent('download'), saved.click()])
    assert.deepEqual(JSON.parse(await readFile(await download.path(), 'utf8')),
      [{account: '001', note: 'Étage'}])

    const current = page.locator('#pills [aria-pressed="true"]').first()
    const original = await current.textContent()
    await page.locator('#pills button:enabled[aria-pressed="false"]').first().click()
    assert.equal(await saved.getAttribute('href'), url)
    await page.getByRole('button', {name: original, exact: true}).click()
    await tile('clean_csv').click()

    // Pause delivery after the server finishes, without guessing how long conversion takes.
    async function finishAfter(change) {
      let release, ready
      const gate = new Promise(resolve => { release = resolve })
      const pending = new Promise(resolve => { ready = resolve })
      await page.route('**/api/run', async route => {
        const response = await route.fetch()
        ready(response)
        await gate
        await route.fulfill({response})
      }, {times: 1})
      await run()
      const result = await (await pending).json()
      assert.ok(result.files.length)
      await change()
      const delivered = page.waitForResponse(r => r.url().endsWith('/api/run'))
      release()
      await (await delivered).finished()
      await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))))
    }
    await finishAfter(() => tile('csv_to_json').click())
    await saved.nth(1).waitFor()
    assert.equal(await page.locator('#out').innerText(), '')
    assert.equal(new Set(await saved.evaluateAll(links => links.map(a => a.href))).size, 2)
    await finishAfter(upload)
    assert.equal(await page.locator('#panel a').count(), 0)
    await run()
    await page.waitForSelector('#out a')
    await page.click('#clear')
    await upload()
    assert.equal(await page.locator('#panel a').count(), 0)
    await page.close()
    console.log(width, 'download recovery and file isolation passed')
  }
} finally {
  await browser.close()
}
