const { test } = require('node:test');
const assert = require('node:assert/strict');
const { chromium } = require('playwright-core');
const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');

test('legacy Android replies accept native messages and preserve JSON as data', () => {
  const html = fs.readFileSync(path.join(__dirname, '../www/index.html'), 'utf8');
  const script = html.match(/<script>([^<]*depdf:reply:[^<]*)<\/script>/)[1];
  const replies = [];
  let receive;
  const window = {
    AndroidBridge: {},
    Capacitor: { fromNative: value => replies.push(value) },
    addEventListener: (type, handler) => { if (type === 'message') receive = handler; }
  };
  require('node:vm').runInNewContext(script, { window });
  const value = { data: { name: 'Résumé "📝" </script>' } };
  const event = { isTrusted: true, source: null, data: 'depdf:reply:' + JSON.stringify(value) };
  receive({ ...event, source: window });
  receive({ ...event, isTrusted: false });
  receive({ ...event, data: 'other' });
  assert.equal(replies.length, 0);
  receive(event);
  assert.equal(replies.length, 1);
  assert.equal(replies[0].data.name, value.data.name);
});

function textPdf({ rich = false, pages = 1, rotation = 0 } = {}) {
  const stream = 'BT /F1 24 Tf 60 660 Td (Alpha) Tj 200 0 Td (Bravo) Tj 200 0 Td (Charlie) Tj -400 -200 Td (Delta Echo Foxtrot) Tj ET';
  const objects = ['<< /Type /Catalog /Pages 2 0 R >>', '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>',
    `<< /Length ${Buffer.byteLength(stream)} >>\nstream\n${stream}\nendstream`, '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>'];
  if (rotation) objects[2] = objects[2].replace('/MediaBox', '/Rotate ' + rotation + ' /MediaBox');
  if (rich) {
    objects[0] = '<< /Type /Catalog /Pages 2 0 R /Names << /EmbeddedFiles << /Names [(notes.txt) 9 0 R] >> >> >>';
    objects[2] = objects[2].replace('/Contents 4 0 R', '/Annots [7 0 R 8 0 R] /Contents 4 0 R');
    objects.push('<< /Title (Analysis example) /Author (<img src=x onerror=globalThis.injected=1>) >>',
      '<< /Type /Annot /Subtype /Link /Rect [60 390 180 410] /A << /S /URI /URI (https://example.com/report) >> >>',
      '<< /Type /Annot /Subtype /Text /Rect [400 400 420 420] /Contents (Reviewer note example) /T (Reviewer) >>',
      '<< /Type /Filespec /F (notes.txt) /EF << /F 10 0 R >> >>',
      '<< /Type /EmbeddedFile /Length 5 >>\nstream\nnotes\nendstream');
  }
  const kids = ['3 0 R'];
  for (let i = 1; i < pages; i++) { objects.push(objects[2]); kids.push(objects.length + ' 0 R'); }
  objects[1] = `<< /Type /Pages /Kids [${kids.join(' ')}] /Count ${pages} >>`;
  let text = '%PDF-1.4\n'; const offsets = [0];
  objects.forEach((o, i) => { offsets.push(Buffer.byteLength(text)); text += `${i + 1} 0 obj\n${o}\nendobj\n`; });
  const xref = Buffer.byteLength(text);
  text += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n${offsets.slice(1).map(n => `${String(n).padStart(10, '0')} 00000 n \n`).join('')}trailer\n<< /Size ${objects.length + 1} /Root 1 0 R ${rich ? "/Info 6 0 R" : ""} >>\nstartxref\n${xref}\n%%EOF\n`;
  return Buffer.from(text);
}

test('PDF viewer interactions (real bundled PDF engine; simulated Android clipboard)', async t => {
  const root = path.resolve(__dirname, '../www');
  const types = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.wasm': 'application/wasm', '.json': 'application/json' };
  const server = http.createServer((req, res) => {
    const file = path.resolve(root, '.' + decodeURIComponent(req.url.split('?')[0] === '/' ? '/index.html' : req.url.split('?')[0]));
    if (!file.startsWith(root + path.sep)) { res.writeHead(403); return res.end(); }
    try { const data = fs.readFileSync(file); res.setHeader('Content-Type', types[path.extname(file)] || 'application/octet-stream'); res.end(data); }
    catch { res.writeHead(404); res.end(); }
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  t.after(() => new Promise(resolve => {
    server.close(resolve);
    server.closeAllConnections();
  }));
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || '/usr/bin/chromium', args: ['--no-sandbox'] });
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport: { width: 412, height: 915 }, hasTouch: true });
  page.setDefaultTimeout(5000);
  const errors = []; page.on('pageerror', e => errors.push(e.message));
  await page.addInitScript(() => {
    window.copies = [];
    window.AndroidBridge = { getVersion: () => '1.0', checkUpdate: () => { window.updateChecks = (window.updateChecks || 0) + 1; }, takeIncomingName: () => '', syncAppearance: () => {}, copyText: text => { window.copies.push(text); return true; } };
    // Observe real word extraction without replacing any worker behavior.
    const NativeWorker = window.Worker;
    window.Worker = class extends NativeWorker {
      constructor(...args) {
        super(...args); this.requests = new Map(); window.viewerWorker = this;
        let testId = -1;
        window.engineRpc = (cmd, payload) => new Promise((resolve, reject) => {
          const id = testId--;
          const receive = e => { if (e.data.id !== id) return; this.removeEventListener('message', receive); e.data.ok ? resolve(e.data) : reject(new Error(e.data.error)); };
          this.addEventListener('message', receive); this.postMessage({ id, cmd, ...payload });
        });
        this.addEventListener('message', e => { if (this.requests.get(e.data.id) === 'words' && e.data.ok) window.testWords = JSON.parse(e.data.json).lines.flatMap(l => l[4]); });
      }
      postMessage(message, ...args) { this.requests.set(message.id, message.cmd); if (message.job?.kind === 'analyze') window.analysisRequest = message.job; return super.postMessage(message, ...args); }
    };
  });
  await page.goto(`http://127.0.0.1:${server.address().port}`);
  await page.waitForFunction(() => document.querySelector('#boot').hidden, null, { timeout: 45000 });
  await page.locator('#md-ok').click({ timeout: 12000 });
  await t.test('batch exports transfer complete PDFs and release temporary files', async () => {
    await page.waitForFunction(() => document.querySelector('#boot').hidden, null, { timeout: 30000 });
    for (const pages of [20, 30]) {
      const result = await page.evaluate(async ({ pages, bytes }) => {
        const input = '/in/batch/' + pages + '.pdf', output = '/out/batch/' + pages + '.pdf';
        const rpc = window.engineRpc;
        await rpc('put', { path: input, buffer: new Uint8Array(bytes).buffer });
        await rpc('job', { job: { kind: 'clean', input, output, options: { watermark: 'Charlie' } } });
        const { buffer } = await rpc('get', { path: output, discard: true });
        const discarded = await rpc('get', { path: output }).then(() => false, () => true);
        await rpc('put', { path: output, buffer });
        const last = await rpc('preview', { path: output, page: pages - 1, zoom: 0.2 });
        const words = JSON.parse((await rpc('words', { path: output, page: pages - 1 })).json);
        await rpc('rm', { paths: [input, output] });
        return { discarded, pages: last.pages, words: words.lines.flatMap(l => l[4].map(w => w[4])) };
      }, { pages, bytes: Array.from(textPdf({ pages })) });
      assert.equal(result.discarded, true);
      assert.equal(result.pages, pages);
      assert.deepEqual(result.words, ['Alpha', 'Bravo', 'Delta', 'Echo', 'Foxtrot']);
    }
  });
  await t.test('startup eraser follows loading, completes the wipe, and supports retry and reduced motion', async () => {
    for (const reducedMotion of ['no-preference', 'reduce']) {
      const startup = await browser.newPage({ viewport: { width: 412, height: 915 }, reducedMotion });
      await startup.addInitScript(() => {
        localStorage.setItem('pdfcleaner.disclaimer.v1', '1');
        const W = window.Worker;
        window.Worker = class extends W { constructor(...args) { super(...args); window.startupWorker = this; } };
      });
      await startup.route('**/worker.js', route => route.fulfill({ contentType: 'text/javascript', body: `
        let id;
        onmessage = ({data}) => {
          if (data.cmd === 'init') { id = data.id; postMessage({type:'boot', stage:'Loading runtime…', pct:50}); }
          if (data.cmd === 'finish') postMessage({id, ok:true});
          if (data.cmd === 'fail') postMessage({id, ok:false, error:'Test startup failure'});
        };
      ` }));
      try {
        await startup.goto('http://127.0.0.1:' + server.address().port);
        await startup.waitForFunction(() => document.querySelector('#boot-track').style.getPropertyValue('--erased') === '50%');
        assert.equal(await startup.locator('#boot img[src="icons/icon-192.png"]').count(), 0);
        assert(await startup.locator('.boot-eraser img').evaluate(img => img.complete && img.naturalWidth > 0));
        if (reducedMotion === 'reduce') assert.equal(await startup.locator('.boot-eraser img').evaluate(img => getComputedStyle(img).animationName), 'none');
        if (process.env.UI_SCREENSHOTS_DIR) {
          fs.mkdirSync(process.env.UI_SCREENSHOTS_DIR, {recursive:true});
          await startup.screenshot({path:path.join(process.env.UI_SCREENSHOTS_DIR, 'boot-' + reducedMotion + '.png')});
        }
        await startup.evaluate(() => window.startupWorker.postMessage({cmd:'fail'}));
        await startup.locator('#boot-retry').waitFor({state:'visible'});
        assert(await startup.locator('#boot').evaluate(node => node.classList.contains('boot-failed')));
        await startup.locator('#boot-retry').click();
        await startup.waitForFunction(() => !document.querySelector('#boot').classList.contains('boot-failed'));
        await startup.evaluate(() => window.startupWorker.postMessage({cmd:'finish'}));
        await startup.waitForFunction(() => document.querySelector('#boot').hidden);
        assert.equal(await startup.locator('#boot-track').evaluate(node => node.style.getPropertyValue('--erased')), '100%');
        assert(await startup.locator('#m-upload').isVisible());
        await startup.locator('#m-settings').click();
        const eraser = startup.getByRole('radio', {name:'Eraser', exact:true});
        assert.equal(await eraser.locator('img').getAttribute('src'), 'icons/tool-eraser.png');
        await eraser.click();
        assert.equal(await startup.locator('#bubble .art-eraser').getAttribute('src'), 'icons/tool-eraser.png');
      } finally { await startup.close(); }
    }
  });
  await t.test('redesigned home stays usable on phones and wide screens without the launcher icon or old tagline', async () => {
    assert.equal(await page.locator('.top img').count(), 0);
    assert(!(await page.locator('#app').textContent()).includes('for data extraction'));
    for (const width of [320, 412, 960]) {
      await page.setViewportSize({ width, height: 915 });
      assert(await page.locator('#m-upload').isVisible()); assert(await page.locator('#m-batch').isVisible());
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
    }
    await page.setViewportSize({ width: 412, height: 915 });
    if (process.env.UI_SCREENSHOTS_DIR) { fs.mkdirSync(process.env.UI_SCREENSHOTS_DIR, { recursive: true }); await page.screenshot({ path: path.join(process.env.UI_SCREENSHOTS_DIR, 'home-light.png'), fullPage: true, animations: 'disabled' }); }
  });
  await t.test('home artwork follows themes until a picture is pinned', async () => {
    await page.click('#m-settings');
    for (const [theme, picture] of [['Soap', 'soap'], ['Eraser', 'eraser'], ['Dark', 'night'], ['Midnight', 'midnight'], ['Sepia', 'sepia'], ['Light', 'ridge']]) {
      await page.getByRole('radio', { name: theme, exact: true }).click();
      assert.equal(await page.getAttribute('html', 'data-picture'), picture);
    }
    await page.click('#picture-list [data-key="ridge"]');
    await page.getByRole('radio', { name: 'Soap', exact: true }).click();
    assert.equal(await page.getAttribute('html', 'data-picture'), 'ridge');
    await page.click('#picture-list [data-key="auto"]');
    assert.equal(await page.getAttribute('html', 'data-picture'), 'soap');
    await page.getByRole('radio', { name: 'System', exact: true }).click();
    await page.click('#back-btn');
  });
  await t.test('settings contain credits and a readable permission/responsibility disclaimer in light and dark themes', async () => {
    await page.locator('#m-settings').click();
    assert.equal(await page.locator('#credits .developer-credit strong').textContent(), 'DePDF developer');
    for (const project of ['PyMuPDF', 'Pyodide', 'Capacitor']) assert((await page.locator('#credits').textContent()).includes(project));
    for (const theme of ['Dark', 'Light']) {
      await page.locator('.theme-chip').filter({ hasText: new RegExp('^' + theme + '$') }).click();
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
      if (process.env.UI_SCREENSHOTS_DIR) await page.screenshot({ path: path.join(process.env.UI_SCREENSHOTS_DIR, 'settings-' + theme.toLowerCase() + '.png'), fullPage: true, animations: 'disabled' });
    }
    await page.locator('#open-disclaimer').click();
    const copy = await page.locator('#modal-disclaimer').textContent();
    for (const text of ['explicit permission', 'developer is not liable', 'applicable law', 'Keep a backup']) assert(copy.includes(text));
    assert(await page.locator('#modal-disclaimer .modal-card').evaluate(c => c.scrollWidth <= c.clientWidth + 1));
    if (process.env.UI_SCREENSHOTS_DIR) await page.screenshot({ path: path.join(process.env.UI_SCREENSHOTS_DIR, 'disclaimer.png'), animations: 'disabled' });
    await page.keyboard.press('Escape');
    await page.locator('.theme-chip').filter({ hasText: /^System$/ }).click();
    await page.locator('#back-btn').click();
  });
  await page.locator('#file-input').setInputFiles({ name: 'selection.pdf', mimeType: 'application/pdf', buffer: textPdf() });
  await page.waitForFunction(() => window.testWords?.length === 6 && document.body.classList.contains('viewer-open'));
  await page.locator('#prev-img').evaluate(img => img.decode());

  await t.test('fit view keeps the entire page inside the stage', async () => {
    for (const [width, height] of [[320, 560], [844, 390], [1400, 900], [412, 915]]) {
      await page.setViewportSize({ width, height });
      const img = await page.locator('#prev-img').boundingBox(), stage = await page.locator('#stage').boundingBox();
      assert(img.width > 0 && img.height > 0);
      assert(img.x >= stage.x - 1 && img.x + img.width <= stage.x + stage.width + 1);
      assert(img.y >= stage.y - 1 && img.y + img.height <= stage.y + stage.height + 1);
      assert.equal(await page.isVisible('#page-rail'), width === 1400);
      assert(await page.isVisible('#quick-analyze'));
    }
  });

  async function word(name) {
    return page.evaluate(name => {
      const w = window.testWords.find(w => w[4] === name), r = document.querySelector('#prev-img').getBoundingClientRect();
      const stage = document.querySelector('#stage').getBoundingClientRect();
      return { x: Math.max(stage.left + 4, Math.min(stage.right - 4, r.left + (w[0] + w[2]) / 2 * r.width)), y: r.top + (w[1] + w[3]) / 2 * r.height };
    }, name);
  }
  async function dock(x, y) {
    await page.locator('#bubble').evaluate((b, { x, y }) => {
      const h = b.parentElement.getBoundingClientRect();
      Object.assign(b.style, { left: `${x - h.left - b.offsetWidth / 2}px`, top: `${y - h.top - b.offsetHeight / 2}px`, right: 'auto', bottom: 'auto', transform: '' });
    }, { x, y });
  }
  const copyCount = () => page.evaluate(() => window.copies.length);
  const lastCopy = () => page.evaluate(() => window.copies.at(-1));

  await t.test('dragging the eraser over words only moves the button and never selects or copies text', async () => {
    const a = await word('Alpha'), c = await word('Charlie'), count = await copyCount();
    await dock(a.x, a.y - 90);
    const before = await page.locator('#bubble').boundingBox();
    await page.mouse.move(a.x, a.y - 90); await page.mouse.down();
    await page.mouse.move(a.x, a.y, { steps: 6 }); await page.mouse.move(c.x, c.y, { steps: 10 }); await page.mouse.up();
    const after = await page.locator('#bubble').boundingBox();
    assert(Math.abs(after.x - before.x) > 10 || Math.abs(after.y - before.y) > 10);
    assert.equal(await copyCount(), count);
    assert.equal(await page.locator('#selrects .hl').count(), 0);
    assert.equal(await page.locator('.modal:not([hidden])').count(), 0);
  });
  await t.test('cancelled and blank strokes do not change the clipboard', async () => {
    const count = await copyCount(), a = await word('Alpha');
    await dock(a.x, a.y - 90); await page.mouse.move(a.x, a.y - 90); await page.mouse.down(); await page.mouse.move(a.x, a.y);
    await page.locator('#bubble').dispatchEvent('pointercancel', { pointerId: 1 }); await page.mouse.up();
    assert.equal(await copyCount(), count);
    await dock(160, 100); await page.mouse.move(160, 100); await page.mouse.down(); await page.mouse.move(230, 100); await page.mouse.up();
    assert.equal(await copyCount(), count);
  });
  await t.test('tapping the eraser still opens cleaning options', async () => {
    await page.locator('#bubble').click();
    await page.waitForFunction(() => document.querySelector('.modal:not([hidden])'));
    await page.keyboard.press('Escape');
  });
  await t.test('text selection handles remain stable while extending selection; Copy uses the native bridge', async () => {
    const a = await word('Alpha'), c = await word('Charlie');
    await page.mouse.move(a.x, a.y); await page.mouse.down(); await page.mouse.move(c.x, c.y, { steps: 10 }); await page.mouse.up();
    await page.locator('#sel-copy').waitFor({ state: 'visible' });
    const handle = await page.locator('.sel-handle').last().elementHandle();
    const h = await handle.boundingBox(), delta = await word('Delta');
    await page.mouse.move(h.x + h.width / 2, h.y + h.height / 2); await page.mouse.down();
    await page.mouse.move(delta.x, delta.y + 18, { steps: 8 }); await page.mouse.up();
    assert(await handle.evaluate(h => h.isConnected));
    await page.locator('#sel-copy').click();
    assert.equal(await lastCopy(), 'Alpha\nBravo\nCharlie\nDelta');
  });
  async function scaleSamples(key) {
    await page.evaluate(() => { window.zoomSamples = []; let n = 0; const frame = () => { window.zoomSamples.push(new DOMMatrixReadOnly(getComputedStyle(document.querySelector('#zoomwrap')).transform).a); if (++n < 22) requestAnimationFrame(frame); }; requestAnimationFrame(frame); });
    await page.keyboard.press(key);
    await page.waitForFunction(() => window.zoomSamples.length === 22);
    return page.evaluate(() => window.zoomSamples);
  }
  await t.test('zoom in and out animate through intermediate scales', async () => {
    const up = await scaleSamples('+');
    assert(new Set(up.map(n => n.toFixed(3))).size > 3); assert(up.at(-1) > 1.3);
    const down = await scaleSamples('-');
    assert(new Set(down.map(n => n.toFixed(3))).size > 3); assert(Math.abs(down.at(-1) - 1) < 0.01);
  });
  await t.test('selection stays accurate after zooming', async () => {
    await scaleSamples('+');
    const a = await word('Alpha'), c = await word('Charlie');
    await page.mouse.move(a.x, a.y); await page.mouse.down(); await page.mouse.move(c.x, c.y, { steps: 12 }); await page.mouse.up();
    await page.locator('#sel-copy').click(); assert.deepEqual((await lastCopy()).split(/\s+/), ['Alpha', 'Bravo', 'Charlie']);
  });
  const cdp = await page.context().newCDPSession(page);
  const touch = (type, points) => cdp.send('Input.dispatchTouchEvent', { type, touchPoints: points.map(([x, y, id]) => ({ x, y, id })) });
  await t.test('touch-dragging the eraser leaves the clipboard and text selection unchanged', async () => {
    await page.keyboard.press('0');
    const a = await word('Alpha'), c = await word('Charlie'), count = await copyCount();
    await dock(a.x, a.y - 90);
    await touch('touchStart', [[a.x, a.y - 90, 1]]);
    await touch('touchMove', [[a.x, a.y, 1]]);
    await touch('touchMove', [[c.x, c.y, 1]]);
    assert.equal(await copyCount(), count);
    await touch('touchEnd', []);
    assert.equal(await copyCount(), count);
    assert.equal(await page.locator('#selrects .hl').count(), 0);
  });
  await t.test('two-finger pinch zooms and subsequent touch panning moves the page', async () => {
    if (await page.locator('#sel-done').isVisible()) await page.locator('#sel-done').click();
    await page.keyboard.press('0');
    await touch('touchStart', [[180, 450, 1], [232, 450, 2]]);
    for (let i = 1; i <= 8; i++) await touch('touchMove', [[180 - i * 5, 450, 1], [232 + i * 5, 450, 2]]);
    await touch('touchEnd', []);
    await page.waitForFunction(() => Number(document.querySelector('#zoomwrap').style.getPropertyValue('--zs')) > 2);
    assert.equal(await page.locator('#selbar').isVisible(), false);
    const before = await page.locator('#zoomwrap').evaluate(w => new DOMMatrixReadOnly(getComputedStyle(w).transform).f);
    await touch('touchStart', [[206, 480, 1]]);
    for (let i = 1; i <= 6; i++) await touch('touchMove', [[206, 480 - i * 15, 1]]);
    await touch('touchEnd', []);
    await page.waitForFunction(before => new DOMMatrixReadOnly(getComputedStyle(document.querySelector('#zoomwrap')).transform).f < before - 50, before);
  });
  await t.test('batch items keep their existing eraser behavior without auto-copy', async () => {
    await page.locator('#viewer-back').click();
    await page.locator('#batch-input').setInputFiles(['batch-one.pdf', 'batch-two.pdf'].map(name => ({ name, mimeType: 'application/pdf', buffer: textPdf() })));
    await page.waitForFunction(() => document.querySelectorAll('#batch-list img').length === 2);
    await page.evaluate(() => { window.testWords = null; });
    await page.locator('#batch-list > li').first().click();
    await page.waitForFunction(() => window.testWords?.length === 6 && !document.querySelector('#card-preview').hidden);
    const a = await word('Alpha'), c = await word('Charlie'), count = await copyCount();
    await dock(a.x, a.y - 90); await page.mouse.move(a.x, a.y - 90); await page.mouse.down();
    await page.mouse.move(a.x, a.y); await page.mouse.move(c.x, c.y); await page.mouse.up();
    assert.equal(await copyCount(), count);
  });
  const richPdf = textPdf({ rich: true });
  await t.test('analysis cards show affected text and pages without changing the original PDF', async () => {
    await page.reload(); await page.waitForFunction(() => document.querySelector('#boot').hidden, null, { timeout: 45000 });
    await page.locator('#file-input').setInputFiles({ name: 'analysis-example.pdf', mimeType: 'application/pdf', buffer: richPdf });
    await page.waitForFunction(() => window.testWords?.length === 6 && document.body.classList.contains('viewer-open'));
    await page.evaluate(() => { document.querySelector('#top').value = '25'; });
    await page.locator('#bubble').click();
    await page.waitForFunction(() => Date.now() - document.querySelector('#modal-opts')._t > 420);
    await page.locator('#o-analyze').click();
    await page.locator('#modal-analysis').waitFor({ state: 'visible' });
    const card = page.locator('#an-grid').getByRole('button', { name: /Text to remove/ });
    await card.click();
    assert.equal(await card.getAttribute('aria-expanded'), 'true');
    const details = await page.locator('#an-detail-list').textContent();
    for (const text of ['Page 1', 'Alpha', 'Bravo', 'Charlie']) assert(details.includes(text));
    assert(!details.includes('Delta')); assert((await page.locator('#an-detail-description').textContent()).includes('nothing has been removed yet'));
    const bytes = await page.evaluate(async () => Array.from(new Uint8Array((await window.engineRpc('get', { path: window.analysisRequest.input })).buffer)));
    assert.deepEqual(bytes, Array.from(richPdf));
    const cardBox = await page.locator('#modal-analysis .modal-card').evaluate(card => ({ width: card.clientWidth, scroll: card.scrollWidth }));
    assert(cardBox.scroll <= cardBox.width + 1);
    if (process.env.VIEWER_SCREENSHOT) await page.screenshot({ path: process.env.VIEWER_SCREENSHOT });
    await page.locator('#an-detail-close').click();
    assert.equal(await card.getAttribute('aria-expanded'), 'false');
    assert(await card.evaluate(button => document.activeElement === button));
  });
  await t.test('summary cards explain links, notes, attachments and properties safely', async () => {
    await page.locator('#an-grid').getByRole('button', { name: /Links/ }).click();
    assert((await page.locator('#an-detail-description').textContent()).includes('printed words stay'));
    assert((await page.locator('#an-detail-status').textContent()).includes('Removal is OFF'));
    assert.equal(await page.locator('#an-detail-list pre').first().textContent(), 'https://example.com/report');
    await page.locator('#an-grid').getByRole('button', { name: /Annotations/ }).click();
    assert((await page.locator('#an-detail-list').textContent()).includes('Reviewer note example'));
    await page.locator('#an-grid').getByRole('button', { name: /Attachments/ }).click();
    assert((await page.locator('#an-detail-list').textContent()).includes('notes.txt'));
    await page.locator('#an-grid').getByRole('button', { name: /Metadata/ }).click();
    assert((await page.locator('#an-detail-list').textContent()).includes('<img src=x onerror=globalThis.injected=1>'));
    assert.equal(await page.locator('#an-detail-list img').count(), 0);
    assert.equal(await page.evaluate(() => window.injected), undefined);
    await page.locator('#an-plan').getByRole('button', { name: /Header/ }).click();
    assert.equal(await page.locator('#an-detail-title').textContent(), 'Text affected by cleanup');
  });
  await t.test('analysis preview agrees with actual cleanup in the bundled web engine', async () => {
    const words = await page.evaluate(async () => {
      const job = { ...window.analysisRequest, kind: 'clean', output: '/out/analysis-check.pdf' };
      await window.engineRpc('job', { job });
      return JSON.parse((await window.engineRpc('words', { path: job.output, page: 0 })).json).lines.flatMap(l => l[4].map(w => w[4]));
    });
    assert.deepEqual(words, ['Delta', 'Echo', 'Foxtrot']);
    const bytes = await page.evaluate(async () => Array.from(new Uint8Array((await window.engineRpc('get', { path: window.analysisRequest.input })).buffer)));
    assert.deepEqual(bytes, Array.from(richPdf));
  });
  await t.test('whole-line watermark typo removes the line in both preview and export', async () => {
    const result = await page.evaluate(async () => {
      const input = window.analysisRequest.input;
      const options = {watermark:'Foxtrott', whole_watermark_lines:true, remove_image_watermarks:false};
      const output = '/out/line-check.pdf';
      const preview = await window.engineRpc('job', {job:{kind:'analyze',input,options}});
      await window.engineRpc('job', {job:{kind:'clean',input,output,options}});
      const words = JSON.parse((await window.engineRpc('words',{path:output,page:0})).json);
      return {affected:preview.details.text.items.map(item=>item.text).join(' '),
        kept:words.lines.flatMap(line=>line[4].map(w=>w[4]))};
    });
    assert.match(result.affected,/Delta Echo Foxtrot/);
    assert.deepEqual(result.kept,['Alpha','Bravo','Charlie']);
  });
  await t.test('rotated footer uses the visible bottom in preview and export', async () => {
    const result = await page.evaluate(async bytes => {
      const input = '/in/rotated.pdf', output = '/out/rotated.pdf';
      await window.engineRpc('put', {path:input, buffer:new Uint8Array(bytes).buffer});
      const options = {footer:'Alpha', header:'Bravo'};
      const preview = await window.engineRpc('job', {job:{kind:'analyze',input,options}});
      await window.engineRpc('job', {job:{kind:'clean',input,output,options}});
      const words = JSON.parse((await window.engineRpc('words',{path:output,page:0})).json);
      return {removed:preview.details.text.items.map(item=>item.text),
        kept:words.lines.flatMap(line=>line[4].map(w=>w[4])).sort()};
    }, Array.from(textPdf({rotation:180})));
    assert.deepEqual(result.removed,['Alpha']);
    assert.deepEqual(result.kept,['Bravo','Charlie','Delta','Echo','Foxtrot']);
  });
  await t.test('batch analysis honors individual PDF settings and identifies the affected file', async () => {
    await page.keyboard.press('Escape');
    await page.locator('#batch-input').setInputFiles(['analysis-A.pdf', 'analysis-B.pdf'].map(name => ({ name, mimeType: 'application/pdf', buffer: richPdf })));
    await page.waitForFunction(() => document.querySelectorAll('#batch-list img').length === 2);
    await page.locator('#batch-list > li').first().click();
    await page.locator('#card-preview').waitFor({ state: 'visible' });
    await page.evaluate(() => { document.querySelector('#top').value = '0'; });
    await page.locator('#viewer-back').click();
    await page.locator('#bubble').click();
    await page.waitForFunction(() => Date.now() - document.querySelector('#modal-opts')._t > 420);
    await page.locator('#o-analyze').click();
    await page.locator('#modal-analysis').waitFor({ state: 'visible' });
    await page.locator('#an-grid').getByRole('button', { name: /Text to remove/ }).click();
    const status = await page.locator('#an-detail-status').textContent();
    assert(status.includes('analysis-A.pdf: No text removal is selected'));
    assert(status.includes('analysis-B.pdf: 3 words'));
    const detail = await page.locator('#an-detail-list').textContent();
    assert(detail.includes('analysis-B.pdf')); assert(!detail.includes('analysis-A.pdf'));
  });
  await t.test('history cleanup is mandatory and explained in analysis', async () => {
    assert(await page.locator('#opt-meta').isChecked()); assert(await page.locator('#opt-meta').isDisabled());
    assert(await page.locator('#opt-extras').isChecked()); assert(await page.locator('#opt-extras').isDisabled());
    await page.locator('#an-grid').getByRole('button', { name: /File history/ }).click();
    assert((await page.locator('#an-detail-description').textContent()).includes('cloud backups'));
    assert((await page.locator('#an-detail-description').textContent()).includes('Earlier saved revisions'));
  });
  await t.test('real bundled engine strips history from cleaned and unlocked exports, including encrypted sources', async () => {
    for (const encrypted of [false, true]) {
      const fixture = path.join(__dirname, 'fixtures', encrypted ? 'history-encrypted.pdf' : 'history-incremental.pdf');
      const bytes = Array.from(fs.readFileSync(fixture));
      for (const kind of ['clean', 'unlock']) {
        const result = await page.evaluate(async ({ bytes, encrypted, kind }) => {
          const input = '/in/history-fixture.pdf', output = '/out/history-fixture.pdf';
          await window.engineRpc('put', { path: input, buffer: new Uint8Array(bytes).buffer });
          const saved = await window.engineRpc('job', { job: { kind, input, output, password: encrypted ? 'fixture-reader' : '', options: { remove_metadata: false, remove_extras: false, remove_image_watermarks: false } } });
          const inspected = await window.engineRpc('job', { job: { kind: 'analyze', input: output, options: { remove_metadata: false, remove_extras: false } } });
          const words = JSON.parse((await window.engineRpc('words', { path: output, page: 0 })).json).lines.flatMap(l => l[4].map(w => w[4]));
          const original = Array.from(new Uint8Array((await window.engineRpc('get', { path: input })).buffer));
          const pdf = new TextDecoder().decode((await window.engineRpc('get', { path: output })).buffer);
          return { original, words, details: inspected.details, report: saved.report, pdf };
        }, { bytes, encrypted, kind });
        assert.deepEqual(result.original, bytes);
        assert.deepEqual(result.words, ['Current', 'version', 'only']);
        assert.equal(result.details.metadata.total, 0); assert.equal(result.details.attachments.total, 0);
        assert(result.details.history.items[0].text.includes('No earlier save chain detected'));
        assert.equal((result.pdf.match(/startxref/g) || []).length, 1);
        assert(!result.pdf.includes('/Prev '));
        const sourcePdf = Buffer.from(bytes).toString('latin1');
        const ids = text => [...(text.match(/\/ID\s*\[([^\]]*)\]/)?.[1] || '').matchAll(/<([0-9a-f]+)>/gi)].map(m => m[1].toLowerCase());
        assert(ids(result.pdf).length > 0); assert(!ids(result.pdf).some(id => ids(sourcePdf).includes(id)));
      }
    }
  });
  await t.test('unlocked cache is bound to document bytes, including across reloads', async () => {
    const source = fs.readFileSync(path.join(__dirname, 'fixtures/history-encrypted.pdf'));
    const other = textPdf();
    const size = Math.max(source.length, other.length);
    const padded = bytes => Buffer.concat([bytes, Buffer.alloc(size - bytes.length, 32)]);
    async function select(bytes) {
      await page.evaluate(bytes => {
        const transfer = new DataTransfer();
        transfer.items.add(new File([new Uint8Array(bytes)], 'same-name.pdf', { type: 'application/pdf', lastModified: 1700000000000 }));
        const input = document.querySelector('#file-input');
        input.files = transfer.files; input.dispatchEvent(new Event('change'));
      }, [...bytes]);
    }
    await page.reload(); await page.waitForFunction(() => document.querySelector('#boot').hidden, null, { timeout: 45000 });
    await select(padded(source));
    await page.locator('#mp-input').fill('fixture-reader'); await page.locator('#mp-ok').click();
    await page.waitForFunction(() => document.querySelector('#busy').hidden && document.querySelector('#prev-img').src.startsWith('blob:'));
    await page.reload(); await page.waitForFunction(() => document.querySelector('#boot').hidden, null, { timeout: 45000 });
    await select(padded(source));
    await page.waitForFunction(() => document.querySelector('#busy').hidden && document.querySelector('#prev-img').src.startsWith('blob:'));
    assert(!(await page.locator('#modal-password').isVisible()), 'identical bytes may reuse the unlocked copy');
    await select(padded(other));
    await page.waitForFunction(() => window.testWords?.some(w => w[4] === 'Alpha'));
    assert.equal(await page.locator('#vt-name').textContent(), 'same-name.pdf');
  });
  await t.test('touch swipes do not change the PDF page; visible arrows navigate and respect page boundaries', async () => {
    await page.reload(); await page.waitForFunction(() => document.querySelector('#boot').hidden, null, { timeout: 45000 });
    await page.locator('#file-input').setInputFiles({ name: 'two-pages.pdf', mimeType: 'application/pdf', buffer: textPdf({ pages: 2 }) });
    await page.waitForFunction(() => document.querySelector('#pg-label').textContent === 'Page 1 of 2');
    assert(await page.locator('#pg-prev').isVisible()); assert(await page.locator('#pg-next').isVisible());
    assert(await page.locator('#pg-prev').isDisabled()); assert(await page.locator('#pg-next').isEnabled());
    await touch('touchStart', [[300, 550, 1]]);
    for (let i = 1; i <= 8; i++) await touch('touchMove', [[300 - i * 25, 550, 1]]);
    await touch('touchEnd', []);
    assert.equal(await page.locator('#pg-label').textContent(), 'Page 1 of 2');
    await page.locator('#pg-next').tap();
    await page.waitForFunction(() => document.querySelector('#pg-label').textContent === 'Page 2 of 2');
    assert(await page.locator('#pg-next').isDisabled()); assert(await page.locator('#pg-prev').isEnabled());
    await touch('touchStart', [[100, 550, 1]]);
    for (let i = 1; i <= 8; i++) await touch('touchMove', [[100 + i * 25, 550, 1]]);
    await touch('touchEnd', []);
    assert.equal(await page.locator('#pg-label').textContent(), 'Page 2 of 2');
    await page.locator('#pg-prev').tap();
    await page.waitForFunction(() => document.querySelector('#pg-label').textContent === 'Page 1 of 2');
    await page.keyboard.press('ArrowRight');
    await page.waitForFunction(() => document.querySelector('#pg-label').textContent === 'Page 2 of 2');
    await page.keyboard.press('ArrowLeft');
    await page.waitForFunction(() => document.querySelector('#pg-label').textContent === 'Page 1 of 2');
  });
  await t.test('updates appear only below Make it yours and checks stay manual', async () => {
    await page.evaluate(() => localStorage.setItem('pdfcleaner.settings.v1', JSON.stringify({autoUpdate: true})));
    await page.reload(); await page.waitForFunction(() => document.querySelector('#boot').hidden, null, { timeout: 45000 });
    assert.equal(await page.evaluate(() => window.updateChecks || 0), 0);
    assert(!(await page.locator('#upd-top').isVisible()));
    for (const status of ['ok', 'none', 'error', 'not_configured']) {
      await page.evaluate(status => window.__onUpdateResult(JSON.stringify({status, current:'1.0'})), status);
      assert(!(await page.locator('#upd-top').isVisible()));
    }
    await page.evaluate(() => window.__onUpdateResult(JSON.stringify({status:'update', latest:'2.0', current:'1.0', notes:'DO NOT DISPLAY CHANGELOG', url:'https://github.com/mken4750-hash/depdf/releases/latest'})));
    assert(await page.locator('#upd-top').isVisible());
    assert.equal(await page.locator('#upd-top').getAttribute('class'), 'menu-btn');
    assert(await page.evaluate(() => document.querySelector('#m-settings').nextElementSibling.id === 'upd-top'));
    assert(!(await page.locator('body').textContent()).includes('DO NOT DISPLAY CHANGELOG'));
    for (const width of [320, 412, 960]) {
      await page.setViewportSize({width, height:915});
      const update = await page.locator('#upd-top').boundingBox(), note = await page.locator('.home-note').boundingBox();
      assert(note.y >= update.y + update.height);
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
    }
    await page.locator('#upd-top').click();
    assert(await page.locator('#card-update').isVisible());
    assert.deepEqual(await page.locator('.settings-stack > section h2').allTextContents(), ['Appearance', 'Lighter visuals', 'Responsible use', 'Saved PDF passwords', 'App updates', 'Credits']);
    assert.equal(await page.locator('#opt-autoupd, #upd-notes').count(), 0);
    await page.locator('#upd-check').click();
    assert.equal(await page.evaluate(() => window.updateChecks), 1);
    await page.evaluate(() => window.__onUpdateResult(JSON.stringify({status:'ok', current:'2.0'})));
    await page.locator('#back-btn').click();
    assert(!(await page.locator('#upd-top').isVisible()));
    await page.setViewportSize({width:412, height:915});
  });
  await t.test('forgetting PDF passwords lists filenames safely and requires confirmation', async () => {
    await page.evaluate(() => new Promise((resolve, reject) => {
      const request = indexedDB.open('pdfcleaner-unlocked', 2);
      request.onsuccess = () => {
        const tx = request.result.transaction(['meta', 'files'], 'readwrite');
        tx.objectStore('meta').clear(); tx.objectStore('files').clear();
        for (const [key, name] of [['one','private.pdf'], ['two','<img src=x onerror=globalThis.injected=1>.pdf']]) {
          tx.objectStore('meta').put({key, name, size:10, t:Date.now()});
          tx.objectStore('files').put({key, buffer:new ArrayBuffer(10)});
        }
        tx.oncomplete = () => resolve(); tx.onerror = () => reject(tx.error);
      };
    }));
    await page.locator('#m-settings').click();
    await page.locator('#uc-clear').click();
    await page.locator('#mc-list li').first().waitFor({ state: 'visible' });
    assert.deepEqual(await page.locator('#mc-list li').allTextContents(), ['private.pdf', '<img src=x onerror=globalThis.injected=1>.pdf']);
    assert.equal(await page.locator('#mc-list img').count(), 0);
    await page.locator('#mc-cancel').click();
    assert(await page.locator('#uc-clear').isEnabled());
    await page.locator('#uc-clear').click(); await page.locator('#mc-ok').waitFor({state:'visible'}); await page.keyboard.press('Escape');
    assert(await page.locator('#uc-clear').isEnabled());
    await page.locator('#uc-clear').click(); await page.locator('#mc-ok').click();
    await page.waitForFunction(() => document.querySelector('#uc-clear').disabled);
    assert.equal(await page.evaluate(() => globalThis.injected), undefined);
    await page.reload(); await page.waitForFunction(() => document.querySelector('#boot').hidden, null, { timeout: 45000 });
    await page.locator('#m-settings').click();
    await page.waitForFunction(() => document.querySelector('#uc-clear').disabled && document.querySelector('#uc-label').textContent === 'No saved PDF passwords');
    if (process.env.UI_SCREENSHOTS_DIR) {
      for (const theme of ['Dark', 'Light']) {
        await page.locator('.theme-chip').filter({hasText: new RegExp('^' + theme + '$')}).click();
        await page.screenshot({path:path.join(process.env.UI_SCREENSHOTS_DIR, 'settings-final-' + theme.toLowerCase() + '.png'), fullPage:true});
      }
    }
  });
  await t.test('Android batch waits for the matching write receipt and counts only successful exports', async () => {
    await page.click('#back-btn');
    await page.evaluate(() => {
      window.writes = [];
      Object.assign(window.AndroidBridge, {
        pickFolder() { window.__onFolderPicked(JSON.stringify({ok:true, name:'QA'})); },
        begin(name) { window.writes.push({ name, bytes:0 }); },
        chunk(data) { window.writes.at(-1).bytes += atob(data).length; },
        finishFolder(ticket, size) { Object.assign(window.writes.at(-1), {ticket, size}); },
        abortExport() {}
      });
    });
    await page.setInputFiles('#batch-input', ['first.pdf', 'second.pdf'].map(name => ({
      name, mimeType:'application/pdf', buffer:textPdf()
    })));
    await page.waitForFunction(() => document.querySelectorAll('#batch-list li').length === 2);
    await page.evaluate(() => document.querySelector('#o-analyze').click());
    await page.click('#an-clean');
    await page.click('#nm-save');
    await page.waitForFunction(() => window.writes[0]?.ticket);
    const first = await page.evaluate(() => window.writes[0]);
    assert(first.bytes > 0 && first.bytes === first.size);
    const receipt = (ticket, ok) => page.evaluate(result => window.__onExportFinished(JSON.stringify(result)),
      { ticket, ok, error:'Storage full' });
    await receipt(first.ticket + 100, true);
    assert.equal(await page.evaluate(() => window.writes.length), 1);
    assert(await page.isHidden('#modal-confirm'));
    await receipt(first.ticket, false);
    await page.waitForFunction(() => window.writes[1]?.ticket);
    await receipt(first.ticket, true);
    assert(await page.isHidden('#modal-confirm'));
    await receipt(await page.evaluate(() => window.writes[1].ticket), true);
    await page.waitForSelector('#modal-confirm:not([hidden])');
    assert.equal(await page.innerText('#mc-title'), '1 of 2 saved');
    assert.match(await page.innerText('#mc-text'), /first.pdf/);
    assert.match(await page.innerText('#batch-list'), /Storage full/);
  });
  await t.test('27 encrypted PDFs accept an editable filename list and clear it on close', async () => {
    await page.reload();
    await page.waitForSelector('#app:not([hidden])', {timeout:60000});
    await page.click('#m-settings');
    await page.getByRole('radio', {name:'Dark',exact:true}).click();
    for (const [width,height] of [[1440,920],[960,600],[844,390],[320,640],[412,915]]) {
      await page.setViewportSize({width,height});
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
      if (process.env.UI_SCREENSHOTS_DIR && [1440,412].includes(width))
        await page.screenshot({path:path.join(process.env.UI_SCREENSHOTS_DIR,'layout-'+width+'.png'),fullPage:true});
    }
    await page.click('#back-btn');
    assert.equal(await page.locator('.plane').count(),0);
    const source=fs.readFileSync(path.join(__dirname,'fixtures/history-encrypted.pdf'));
    const names=Array.from({length:27},(_,i)=> (i+1)+'.Report-2026.'+(i+1)+'.pdf');
    names.splice(0,2,'Report.pdf','1.Report.pdf');
    const math=(n,kind)=>n+'.-ArtofCE-Advanced-Mathematical-Concepts-'+kind+'-132-CEMAR27.pdf';
    names.splice(2,4,math(14,'Questionnaire'),math(14,'AnswerKey'),math(15,'Questionnaire'),math(15,'AnswerKey'));
    await page.setInputFiles('#batch-input',names.map((name,i)=>({
      name,mimeType:'application/pdf',buffer:Buffer.concat([source,Buffer.from('\n% list '+i)])
    })));
    await page.click('#mc-ok');
    const box=page.locator('#bpw-import');
    const toggle=page.locator('#bpw-toggle');
    await toggle.waitFor({timeout:60000});
    assert.equal(await toggle.getAttribute('aria-expanded'),'false');
    assert.equal(await box.isVisible(),false);
    assert.equal(await page.locator('#bpw-add + #bpw-toggle').count(),1);
    await toggle.click();
    await box.waitFor({timeout:60000});
    const filledNames=()=>page.locator('.bpw-main').evaluateAll(rows=>Object.fromEntries(
      rows.filter(r=>r.querySelector('input').value).map(r=>[r.querySelector('span').textContent,r.querySelector('input').value])
    ));
    await box.fill('15 Advanced Mathematical Concepts Answer Key = ans:15\n\n \n14 ArtofCE Advanced Mathematical Concepts Questionaire 132 CEMAR27.pdf\n\nq14!\n\n\n15 Questionnaire = q15');
    assert.deepEqual(await filledNames(),{[math(15,'AnswerKey')]:'ans:15',[math(14,'Questionnaire')]:'q14!',[math(15,'Questionnaire')]:'q15'});
    await box.fill('14 Advanced Math Concepts Questionnaire = sample\n\n15 Math Answer Key - a:b=c!');
    assert.deepEqual(await filledNames(),{[math(14,'Questionnaire')]:'sample',[math(15,'AnswerKey')]:'a:b=c!'});
    await box.fill('16 Advanced Mathematical Concepts Answer Key = wrong\nQuestionnaire = ambiguous\n15 Advanced Mathematical Concepts = ambiguous');
    assert.deepEqual(await filledNames(),{});
    for (const [width,height] of [[844,390],[320,640],[1440,920],[412,915]]) {
      await page.setViewportSize({width,height});
      assert(await page.locator('#modal-bpw .sheet-body').evaluate(el=>el.scrollWidth<=el.clientWidth+1));
      if (process.env.UI_SCREENSHOTS_DIR && [412,1440].includes(width)) {
        await box.scrollIntoViewIfNeeded();
        await page.screenshot({path:path.join(process.env.UI_SCREENSHOTS_DIR,'password-list-'+width+'.png')});
      }
    }
    await box.fill('Report.pdf\n\n   \nPassword: first\n\n\n1.Report.pdf = second');
    await toggle.click();
    assert.equal(await box.isVisible(),false);
    assert.equal(await page.locator('.bpw-main input').evaluateAll(inputs=>inputs.filter(i=>i.value).length),2);
    await toggle.click();
    await box.fill('Report.pdf = first\n1.Report.pdf = second');
    assert.deepEqual(await page.locator('.bpw-main').evaluateAll(rows=>Object.fromEntries(
      rows.filter(r=>r.querySelector('input').value).map(r=>[r.querySelector('span').textContent,r.querySelector('input').value])
    )),{'Report.pdf':'first','1.Report.pdf':'second'});
    await box.fill('');
    await page.evaluate(()=>{ window.AndroidBridge.pastePasswordText=()=> 'Report.pdf = native'; });
    await page.click('#bpw-paste-list');
    assert.equal(await box.inputValue(),'Report.pdf = native');
    await page.evaluate(()=>{ window.AndroidBridge.pastePasswordText=()=> ' spaced '; });
    await page.click('#bpw-paste');
    assert.equal(await page.locator('#bpw-all').inputValue(),' spaced ');
    await page.locator('#bpw-all').fill('');
    await page.evaluate(()=>{ delete window.AndroidBridge.pastePasswordText; });
    await box.fill('');
    const text=names.map(n=>n+' = fixture-reader').join('\n');
    await page.evaluate(value=>Object.defineProperty(navigator,'clipboard',{value:{readText:async()=>value}}),text);
    await page.click('#bpw-paste-list');
    await page.waitForFunction(()=>document.querySelector('#bpw-report').textContent.startsWith('27 of 27'));
    assert.equal(await box.inputValue(),text);
    const fields=page.locator('.bpw-main input');
    assert.deepEqual(await fields.evaluateAll(inputs=>inputs.map(i=>i.value)),Array(27).fill('fixture-reader'));
    await fields.first().fill('manual');
    await box.fill('Unknown.pdf - test');
    assert.equal(await fields.first().inputValue(),'manual');
    assert.equal(await fields.last().inputValue(),'');
    await fields.first().fill('');
    assert.match(await page.innerText('#bpw-report'), /^0 of 27/);
    await box.fill('Report.pdf = fixture-reader\n1.Report.pdf = wrong');
    await page.click('#bpw-ok');
    await page.waitForFunction(()=>!document.querySelector('#bpw-ok').disabled &&
      document.querySelectorAll('.bpw-main input:disabled').length===1, null, {timeout:30000});
    await box.fill('Report.pdf = fixture-reader');
    assert.match(await page.innerText('#bpw-report'), /^0 of 26 PDFs filled\. Press/);
    assert.equal(await page.locator('.bpw-main input:enabled').evaluateAll(inputs=>inputs.some(i=>i.value)),false);
    await box.fill(text);
    await page.click('#bpw-ok');
    await page.waitForSelector('#modal-bpw',{state:'hidden',timeout:60000});
    assert.equal(await box.inputValue(),'');
    assert.equal(await toggle.getAttribute('aria-expanded'),'false');
  });
  await t.test('no uncaught page errors', () => assert.deepEqual(errors, []));
});
