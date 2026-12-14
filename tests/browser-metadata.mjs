// Use a running local Convert Flower server and the existing Chrome installation.
// Only the tool list comes from the server. No personal files are opened.
import assert from 'node:assert/strict'
import {chromium} from 'playwright-core'

const browser = await chromium.launch({channel: 'chrome'})
try {
  for (const width of [320, 1280]) {
    const page = await browser.newPage({viewport: {width, height: 820}})
    page.setDefaultTimeout(5000)
    const metadata = Object.fromEntries(Array.from({length: 55}, (_, i) => ['field' + i, i]))
    metadata.tags = {GPSInfo: {GPSLatitude: 'example'}, Artist: '<sample>'}
    let result = {metadata}
    await page.route('**/api/upload', r => r.fulfill({json: {
      token: 'demo', name: 'sample.png', identify: {},
      petals: [{id: 'privacy', actions: ['inspect']}],
    }}))
    await page.route('**/api/run', r => r.fulfill({json: {status: 'completed', ...result}}))
    await page.goto('http://127.0.0.1:' + (Number(process.argv[2]) || 8765) + '/')
    await page.waitForSelector('#pills button')
    await page.setInputFiles('#pick', {name: 'sample.png', mimeType: 'image/png', buffer: Buffer.alloc(1)})
    async function inspect() {
      await page.locator('#form .go').click()
      await page.waitForSelector('#out .result')
      return page.innerText('#out')
    }
    const text = await inspect()
    assert.match(text, /GPSLatitude/)
    assert.match(text, /<sample>/)
    assert.equal(await page.locator('#out tr').count(), 30)
    assert.equal(await page.locator('#out tr.hot').count(), 2)
    assert.equal(await page.locator('#out tr.hot:first-child').count(), 1)
    assert.match(text, /27 more/)
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
    result = {metadata: Object.fromEntries(Array.from({length: 35}, (_, i) => ['Owner' + i, i]))}
    assert.match(await inspect(), /35 fields/)
    result = {metadata: {shared_location: 'Test location', compressed_image_sha256: 'checksum',
                         one: {two: {three: {four: {five: 1}}}}}}
    const nested = await inspect()
    assert.match(nested, /Test location/)
    assert.doesNotMatch(nested, /checksum/)
    assert.match(nested, /nested details are omitted/)
    result = {details: {title: 'Inventory', rows: 3}}
    assert.match(await inspect(), /Inventory/)
    assert.equal(await page.locator('#out .warn, #out .hot').count(), 0)
    await page.close()
    console.log(width, 'metadata preview passed')
  }
} finally {
  await browser.close()
}
