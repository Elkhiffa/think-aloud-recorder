'use strict';

/**
 * Bounded browser acceptance for the actual recorder, desk and review HTML/CSS/JS.
 * All state, vocabulary and video are explicitly synthetic. The native bridge
 * is replaced before navigation; no recording, uploads, device access or user
 * files are involved. This does not establish native WebView2/OBS acceptance.
 *
 * Run: node tests/test_ui_browser.cjs
 * Supply Playwright through NODE_PATH or PLAYWRIGHT_MODULE when not installed
 * in this project. Existing Edge is used; no browser/dependency is downloaded.
 * Optional: TAR_UI_CHANNEL, TAR_UI_OUTPUT (default work/visual-acceptance),
 * TAR_UI_ONLY=<recorder|settings|new|first|device|window|vocabulary|update|desk|review> runs one group.
 *
 * Main window (ui/index.html) follows docs/plans/2026-10-19-redesign.md: a 720×520 page with a self-drawn
 * title bar, a full-height record block on the left and a right column (games, alert, last session, library
 * and insight cards), and one #sheet overlay for settings (游戏 | 通用) and the 'new' / 'first' wizards.
 * Session rows, filters and row actions live in the desk window (ui/desk.html). Light appearance only.
 */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');

const root = path.resolve(__dirname, '..');
const output = path.resolve(process.env.TAR_UI_OUTPUT || path.join(root, 'work', 'visual-acceptance'));
const read = name => fs.readFileSync(path.join(root, name), 'utf8');
const clone = value => JSON.parse(JSON.stringify(value));
const bundledWords = read('vocabularies/uiux-terms.txt').split(/\r?\n/).map(word=>word.trim()).filter(word=>word&&!word.startsWith('#'));
const bundledVocabulary = {id:'bundled-uiux-browser-fixture',name:'uiux-terms.txt',words:bundledWords};
const MAIN = { width: 720, height: 520 }; // initial = minimum main window size (app.py)
const words = [
  '这是合成测试：这个入口很显眼，但我没找到返回的地方。',
  '这是合成测试：我猜这个标记表示任务还没完成。',
  '这是合成测试：我想先绕到右边，看看有没有别的路线。',
  '这是合成测试：原来点这里就能过去，比我预想的简单。',
];
const importedFiles = [
  { id: 'synthetic-game', name: '示例游戏词库.txt', words: ['测试关卡', '交互入口'] },
  { id: 'synthetic-characters', name: '示例角色词库.scel', words: ['测试角色', '交互入口'] },
];
const referenceVocabulary = { id: 'synthetic-reference', name: '示例交互术语.txt', words: ['交互入口', '确认反馈'] };
const GAME_PAYLOAD_KEYS = ['name', 'game', 'window', 'vault', 'hotword_manual', 'game_hotword_files', 'expected_vocabulary_revision', 'confirmed_vault', 'playtest_of', 'playtest_target'];
const GENERAL_PAYLOAD_KEYS = ['source', 'monitor', 'mic', 'preset', 'encoder', 'language', 'transcription_provider', 'record_inputs', 'mic_alert', 'video_insertion', 'general_hotword_files', 'expected_vocabulary_revision', 'library_root'];

function snapshot(overrides = {}) {
  return {
    config: {
      game: '示例游戏 · 合成测试', vault: 'D:\\synthetic-only\\think-aloud-database', library_root: 'D:\\synthetic-only',
      preset: '均衡 1080p30', source: '游戏窗口', window: 'synthetic-window', monitor: 'synthetic-display',
      mic: 'synthetic-mic', language: 'zh', hotwords: '交互入口\n确认反馈',
      hotword_files: [clone(referenceVocabulary)], general_hotword_files: [clone(referenceVocabulary)], game_hotword_files: [],
      hotword_manual: '', transcription_provider: 'qwen', configured: true,
    },
    presets: [
      { id: 'synthetic-one', name: '示例游戏 · 合成测试', game: '示例游戏 · 合成测试', vault: 'D:\\synthetic-only\\think-aloud-database' },
      { id: 'synthetic-two', name: '另一个示例游戏', game: '另一个示例游戏', vault: 'D:\\synthetic-only\\another-game' },
    ],
    active_preset_id: 'synthetic-one',
    default_hotword_files: [bundledVocabulary],
    suggested_vault: 'D:\\synthetic-only\\think-aloud-database',
    readiness: { ready: true, checking: false, errors: [], checked_at: 123 },
    activity: { busy: false, kind: 'idle', status: '待开始', detail: '' },
    background_jobs: [{ session_id: 'synthetic-session-0', state: 'running', detail: '合成测试进度：正在整理，可继续录制。' }],
    insight: { insights: 6, latest: { name: '合成报告.md', modified: 1790130434 } },
    sessions: Array.from({ length: 14 }, (_, i) => ({
      id: `synthetic-session-${i}`, game: i % 3 === 2 ? '另一个示例游戏' : '示例游戏', path: `D:\\synthetic-only\\think-aloud-database\\synthetic-session-${i}`,
      created: `2026-09-${String(22 - i).padStart(2, '0')}T10:30:00`, duration: 438 + i * 61,
      state: i === 0 ? '转写中' : '可回看', test: true,
      ...(i===1?{title:'清河探索与初次止戈',session_name:'清河探索与初次止戈',activity_details:'清河任务 + 野外探索 + 止戈 + 萌宠争锋 + 城镇养成 + 装备比较与资源收集',preprocessing:{state:'complete',events:8}}:{}),
    })),
    devices: {
      window: [{ itemName: '示例游戏窗口（合成测试）', itemValue: 'synthetic-window', itemEnabled: true }],
      monitor: [{ itemName: '示例显示器（合成测试）', itemValue: 'synthetic-display', itemEnabled: true }],
      mic: [{ itemName: '示例麦克风（合成测试）', itemValue: 'synthetic-mic', itemEnabled: true }],
    },
    model: { state: 'missing', downloaded_bytes: 0, total_bytes: 100 },
    ocr: { state: 'missing', downloaded_bytes: 0, total_bytes: 68049623, error: null, revision: 'synthetic-ocr', builtin: false },
    capabilities: { cloud_key: true },
    ...overrides,
  };
}
// A finished last session: problems, a quote and a review link.
const completeSession = () => ({
  id: 'synthetic-complete', game: '示例游戏', path: 'D:\\synthetic-only\\think-aloud-database\\synthetic-complete', test: true,
  created: '2026-09-23T20:05:00', duration: 3725, state: '可回看', session_name: '清河探索与初次止戈',
  preprocessing: { state: 'complete', events: 8, kinds: { obstacle: 2, confusion: 3, cost: 1, suggestion: 4 },
    quote: { text: '这个入口很显眼但我没找到返回', at: 754, kind: 'obstacle' } },
});

function reviewHTML(gaps = 0) {
  const data = {
    id: 'synthetic-review', title: '示例游戏 · 合成回看', created: '2026-09-22T10:30:00',
    desktop: true, test: true, video: '/synthetic.webm',
    voice_notice: gaps ? {source: gaps === 1 ? 'meter' : 'track',
      ranges: Array.from({length: gaps}, (_, i) => ({start: 2 + i * 48, end: 35 + i * 48}))} : null,
    segments: Array.from({ length: 48 }, (_, i) => ({ start: i, end: i + 0.95, text: words[i % words.length] })),
  };
  const values = {
    TITLE: data.title, DATA: JSON.stringify(data), CSS: read('ui/review.css'), JS: read('ui/review.js'), FINDINGS_JS: read('ui/findings.js'), FINDINGS_CSS: read('ui/findings.css'),
    FONTS: '', PLYR_CSS: read('ui/vendor/plyr/plyr.css'), PLYR_JS: read('ui/vendor/plyr/plyr.min.js'),
    PLYR_SVG: read('ui/vendor/plyr/plyr.svg'), LICENSE: 'Synthetic acceptance fixture; bundled Plyr license applies',
  };
  return read('player.html').replace(/%%([A-Z_]+)%%/g, (_, key) => {
    assert.ok(Object.hasOwn(values, key), `Unknown review template placeholder: ${key}`);
    return values[key];
  });
}

const evidence = {
  scope: 'Synthetic browser acceptance only. Actual source UI with a fake native bridge and generated test-pattern video. No OBS, microphone, cloud or user data.',
  source: execFileSync('git', ['rev-parse', 'HEAD'], { cwd: root, encoding: 'utf8' }).trim(),
  checks: [], screenshots: [], errors: [],
};
let media = null;
const server = http.createServer((request, response) => {
  const url = new URL(request.url, 'http://127.0.0.1');
  if (url.pathname === '/fixture') { response.setHeader('Content-Type', 'text/html'); response.end('<!doctype html><title>Synthetic fixture generator</title>'); return; }
  if (url.pathname === '/review') { response.setHeader('Content-Type', 'text/html; charset=utf-8'); response.end(reviewHTML(Number(url.searchParams.get('gaps')))); return; }
  if (url.pathname === '/synthetic.webm' && media) {
    evidence.mediaRequests ||= []; evidence.mediaRequests.push({ range: request.headers.range || null, bytes: media.length });
    response.setHeader('Content-Type', 'video/webm'); response.setHeader('Accept-Ranges', 'bytes');
    const range = /^bytes=(\d+)-(\d*)$/.exec(request.headers.range || '');
    if (range) {
      const start = Number(range[1]), end = Math.min(range[2] ? Number(range[2]) : media.length - 1, media.length - 1);
      if (start > end) { response.writeHead(416, { 'Content-Range': `bytes */${media.length}` }); response.end(); return; }
      response.writeHead(206, { 'Content-Range': `bytes ${start}-${end}/${media.length}`, 'Content-Length': end - start + 1 });
      response.end(media.subarray(start, end + 1)); return;
    }
    response.setHeader('Content-Length', media.length); response.end(media); return;
  }
  if (url.pathname.startsWith('/ui/')) {
    const file = path.resolve(root, '.' + decodeURIComponent(url.pathname));
    if (file.startsWith(path.join(root, 'ui') + path.sep) && fs.existsSync(file) && fs.statSync(file).isFile()) {
      const mime = { '.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'text/javascript', '.svg': 'image/svg+xml', '.ico': 'image/x-icon' };
      response.setHeader('Content-Type', mime[path.extname(file)] || 'application/octet-stream'); response.end(fs.readFileSync(file)); return;
    }
  }
  response.writeHead(404); response.end('Synthetic test route not found');
});

async function check(name, task) {
  try { const details = await task(); evidence.checks.push({ name, pass: true, ...(details === undefined ? {} : { details }) }); }
  catch (error) { evidence.checks.push({ name, pass: false, error: error.message }); console.error(`FAIL: ${name}\n${error.stack}`); }
}
async function screen(page, name) {
  await page.screenshot({ path: path.join(output, `${name}.png`), animations: 'disabled' });
  evidence.screenshots.push(`${name}.png`);
}
async function box(page, selector) {
  const result = await page.locator(selector).boundingBox(); assert.ok(result, `${selector} is visible`); return result;
}
const closeEnough = (a, b, label) => assert.ok(Math.abs(a - b) <= 1, `${label}: ${a} versus ${b}`);
async function unchangedBounds(page, selector, action) {
  const before = await box(page, selector); await action(); const after = await box(page, selector);
  for (const key of ['x', 'y', 'width', 'height']) closeEnough(before[key], after[key], `${selector}.${key}`);
}
async function noHorizontalOverflow(page) {
  const result = await page.evaluate(() => ({ width: innerWidth, scroll: document.documentElement.scrollWidth }));
  assert.ok(result.scroll <= result.width + 1, JSON.stringify(result));
}
async function assertInsideViewport(page, selector) {
  const rect = await box(page, selector), viewport = page.viewportSize();
  assert.ok(rect.x >= -1 && rect.y >= -1 && rect.x + rect.width <= viewport.width + 1 && rect.y + rect.height <= viewport.height + 1, `${selector} outside ${JSON.stringify(viewport)}: ${JSON.stringify(rect)}`);
}
// Number of rendered text lines (distinct line boxes) inside an element.
async function textLines(page, selector) {
  return page.locator(selector).evaluate(node => { const range = document.createRange(); range.selectNodeContents(node); return new Set([...range.getClientRects()].filter(r => r.width > 0).map(r => Math.round(r.top))).size; });
}
async function patchSnapshot(page, patch) {
  await page.evaluate(value => { Object.assign(window.__syntheticFixture.snapshot, value); }, patch);
}
async function pollNow(page) { await page.evaluate(() => poll()); }
async function calls(page, method) {
  return page.evaluate(name => window.__syntheticFixture.calls.filter(call => call.method === name), method);
}
const sheet = page => page.locator('#sheet');
async function openSettings(page, tab = 'game') {
  await page.locator('#settingsButton').click(); await sheet(page).waitFor({ state: 'visible' });
  assert.equal(await page.locator('#sheetTitle').innerText(), '设置');
  if (tab === 'general') await page.locator('#tabGeneral').click();
  assert.equal(await page.locator(tab === 'general' ? '#tabGeneral' : '#tabGame').evaluate(n => n.classList.contains('on')), true);
}
// A game tab that does not fit is reached through 更多.
async function clickGame(page, selector) {
  const tab = page.locator('#gameTabs ' + selector);
  if (!(await tab.isVisible())) await page.locator('#gamesMoreButton').click();
  await tab.click();
}
async function closeSheet(page) {
  if (await page.locator('#actionDialog').evaluate(n => n.open)) await page.locator('#actionFooter button').first().click();
  if (await sheet(page).isVisible()) await page.locator('#wizardCancel').click();
  await sheet(page).waitFor({ state: 'hidden' });
}
// After any check on a shared page, leave no dialog or sheet open for the next one.
async function pageCheck(page, name, task) {
  await check(name, async () => { try { return await task(); } finally { await page.evaluate(() => { const dialog = document.querySelector('#actionDialog'); if (dialog?.open) dialog.close(); if (typeof sheetOpen === 'function' && sheetOpen()) closeSheet(); }).catch(() => {}); } });
}
async function stepLabels(page) { return page.locator('#wizardSteps span').evaluateAll(nodes => nodes.map(n => ({ text: n.textContent.replace(/^\d+/, ''), on: n.classList.contains('on') }))); }
async function bridge(page, state = snapshot()) {
  await page.addInitScript(({ state, imported }) => {
    window.__syntheticFixture = { snapshot: state, imported, calls: [], layout: null, polls: 0, refreshSequence: 0, refreshSnapshot: null, saveFailure: '', directory: 'D:\\synthetic-only\\chosen-folder' };
    window.pywebview = { api: new Proxy({}, { get: (_, method) => async (...args) => {
      const fixture = window.__syntheticFixture;
      if (method === 'get_state') { fixture.polls++; return { ok: true, data: JSON.parse(JSON.stringify(fixture.snapshot)) }; }
      // Frame colour is set on every load; it is window chrome, not a user action.
      if (method === 'win_set_frame_color') return { ok: true };
      if (method === 'get_microphone_state') return { ok: true, data: { session_id: fixture.snapshot.activity?.active_id || null, state: 'signal', level: .5, quiet_seconds: 0 } };
      fixture.calls.push({ method, args });
      if (method === 'update_action') {
        if (fixture.updateFailure) return {ok:false,error:fixture.updateFailure};
        const u=fixture.snapshot.updates, request=args[0];
        if(request.action==='check')Object.assign(u,{state:'checking',include_prerelease:request.include_prerelease,error:''});
        if(request.action==='download')Object.assign(u,{state:'downloading',downloaded_bytes:0,error:''});
        if(request.action==='cancel'){
          if(u.cancel_pending){if(fixture.confirmUpdateCancel){u.cancel_pending=false;u.error='已取消这次安装，当前版本保留。';fixture.snapshot.closing=false;}}
          else Object.assign(u,{state:u.latest_version?'available':'idle',downloaded_bytes:0,error:''});
        }
        if(request.action==='install')fixture.snapshot.closing=true;
        return {ok:true,data:JSON.parse(JSON.stringify(u))};
      }
      if (method === 'refresh_devices') {
        const id = fixture.refreshSequence++ ? `fixture-refresh-${fixture.refreshSequence}` : 'fixture-refresh';
        if (fixture.refreshSnapshot) Object.assign(fixture.snapshot, JSON.parse(JSON.stringify(fixture.refreshSnapshot)));
        fixture.snapshot.device_refresh = { id, state: 'succeeded' };
        return { ok: true, accepted: true, data: { refresh_id: id } };
      }
      if (method === 'open_capture_picker') return { ok: true, data: { opened: true } };
      if (method === 'capture_pictures') {
        const picture = 'data:image/svg+xml,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="240" height="150"><rect width="240" height="150" fill="#6a8f6b"/><text x="12" y="80" fill="#fff" font-size="18">synthetic picture</text></svg>');
        return { ok: true, data: { pictures: (fixture.snapshot.devices?.[args[0]] || []).map(item => ({ ...item, picture })) } };
      }
      if (method === 'refresh_device_inventory') {
        const id=`fixture-inventory-${fixture.refreshSequence++}`;
        if(fixture.refreshSnapshot)Object.assign(fixture.snapshot,JSON.parse(JSON.stringify(fixture.refreshSnapshot)));
        fixture.snapshot.device_inventory={id,state:fixture.holdInventory?'running':'succeeded',window_selection:fixture.snapshot.device_inventory?.window_selection||fixture.snapshot.readiness?.window_selection};
        return {ok:true,data:{inventory_id:id}};
      }
      if (method === 'delete_preset') {
        const preset = fixture.snapshot.presets.find(item => item.id === args[0]);
        if (!preset) return { ok: false, error: '合成测试：这个游戏已不在设置中。' };
        const options = args[1] || {};
        // Slow on purpose: a second click lands while the first request is still running.
        return new Promise(resolve => setTimeout(() => {
          fixture.snapshot.presets = fixture.snapshot.presets.filter(item => item !== preset);
          if (fixture.snapshot.active_preset_id === preset.id) { const next = fixture.snapshot.presets[0]; fixture.snapshot.active_preset_id = next?.id || null; if (next) fixture.snapshot.config = { ...fixture.snapshot.config, game: next.name, vault: next.vault }; }
          resolve({ ok: true, data: { name: preset.name, vault: preset.vault, recycled: options.delete_data === true, data_error: '', active_preset_id: fixture.snapshot.active_preset_id } });
        }, 300));
      }
      if (method === 'select_preset') {
        const preset = fixture.snapshot.presets.find(item => item.id === args[0]);
        if (!preset) return { ok: false, error: '合成测试：预设不存在。' };
        fixture.snapshot.active_preset_id = preset.id; fixture.snapshot.config = { ...fixture.snapshot.config, game: preset.name, vault: preset.vault };
        return { ok: true, data: {} };
      }
      if (method === 'save_preset' || method === 'save_general') {
        if (fixture.saveFailure) return { ok: false, error: fixture.saveFailure };
        return { ok: true, data: { id: args[1] || 'synthetic-created' } };
      }
      if (method === 'choose_directory') return { ok: true, data: { path: fixture.directory } };
      if (method === 'choose_hotword_files') return { ok: true, data: { files: fixture.imported } };
      if (method === 'get_layout') return { ok: true, data: fixture.layout };
      if (method === 'layout_action') {
        const status = fixture.layoutStatus || { available: false };
        if (args[0] === 'enable') Object.assign(status, { enabled: true, current: true });
        return { ok: true, data: { ...status } };
      }
      if (method === 'install_skills') return { ok: true, data: { source: 'synthetic', results: [
        { agent: 'Claude Code', skill: 'think-aloud-judgments', state: 'installed', backup: null, extra_files: [] },
        { agent: 'Claude Code', skill: 'think-aloud-export', state: 'installed', backup: null, extra_files: [] },
        { agent: 'Claude Code', skill: 'think-aloud-insight', state: 'updated', backup: 'D:\\synthetic-only\\backup', extra_files: [] }] } };
      if (method === 'open_layout_guide') return { ok: true, data: { requested: true } };
      if (method === 'ocr_action') {
        Object.assign(fixture.snapshot.ocr, args[0] === 'pause' ? { state: 'paused' } : { state: 'downloading', downloaded_bytes: 21000000 });
        return { ok: true, data: { ...fixture.snapshot.ocr } };
      }
      if (method === 'save_layout') { fixture.layout = { ...fixture.layout, [args[0]]: args[1] }; return { ok: true }; }
      if (['ready', 'copy_path', 'open_folder', 'open_document', 'open_bailian_console', 'open_dictionary_site', 'save_cloud_key',
        'open_desk', 'open_review', 'process_session', 'stop_recording', 'win_minimize', 'win_toggle_maximize', 'win_close'].includes(method)) return { ok: true };
      throw new Error(`Synthetic harness did not authorize native action: ${String(method)}`);
    } }) };
  }, { state, imported: importedFiles });
}
async function mainPage(context, origin, state = snapshot(), viewport = MAIN) {
  const page = await context.newPage(); await page.setViewportSize(viewport); await bridge(page, state);
  await page.goto(origin + '/ui/index.html'); await page.waitForFunction(() => window.__syntheticFixture.polls > 0 && store.connected);
  return page;
}

async function makeSyntheticVideo(browser, origin) {
  const page = await browser.newPage();
  try {
    await page.goto(origin + '/fixture');
    const bytes = await page.evaluate(async () => {
      const canvas = document.createElement('canvas'); canvas.width = 960; canvas.height = 540; document.body.append(canvas);
      const ctx = canvas.getContext('2d'), stream = canvas.captureStream(0), chunks = [];
      const track = stream.getVideoTracks()[0];
      if (typeof track.requestFrame !== 'function') throw new Error('This browser cannot explicitly capture synthetic canvas frames.');
      const format = ['video/webm;codecs=vp8', 'video/webm'].find(value => MediaRecorder.isTypeSupported(value));
      if (!format) throw new Error('This installed browser cannot encode the synthetic WebM fixture.');
      const recorder = new MediaRecorder(stream, { mimeType: format });
      recorder.ondataavailable = event => { if (event.data.size) chunks.push(event.data); };
      const stopped = new Promise(resolve => { recorder.onstop = resolve; });
      function draw(frame) {
        ctx.fillStyle = '#252b29'; ctx.fillRect(0, 0, 960, 540);
        for (let x = 0; x < 960; x += 48) { ctx.strokeStyle = '#44504a'; ctx.strokeRect(x, 0, 48, 540); }
        for (let y = 0; y < 540; y += 48) { ctx.strokeStyle = '#44504a'; ctx.strokeRect(0, y, 960, 48); }
        ctx.fillStyle = '#ece7dc'; ctx.font = 'bold 40px sans-serif'; ctx.fillText('SYNTHETIC UI TEST', 64, 220);
        ctx.font = '24px sans-serif'; ctx.fillText('Generated test pattern - no game or microphone capture', 64, 264);
        ctx.fillStyle = '#b64b37'; ctx.fillRect(64, 325, 32 + frame * 25, 8);
      }
      draw(0); const started = new Promise(resolve => { recorder.onstart = resolve; }); recorder.start(); await started;
      for (let frame = 1; frame <= 20; frame++) { draw(frame); track.requestFrame(); await new Promise(resolve => setTimeout(resolve, 100)); }
      recorder.stop(); await stopped; stream.getTracks().forEach(track => track.stop());
      const result = new Uint8Array(await new Blob(chunks, { type: format }).arrayBuffer());
      if (result.length < 1000) throw new Error(`Synthetic MediaRecorder fixture has no usable video frames (${result.length} bytes).`);
      return Array.from(result);
    });
    media = Buffer.from(bytes);
  } finally { await page.close(); }
}

// ---------------------------------------------------------------- main window (idle, alert, recording)
// Every visible line of an element: a clamped reason may hold at most this many lines.
async function lineBoxes(page, selector) {
  return page.locator(selector).evaluateAll(nodes => nodes.map(node => Math.round(node.getBoundingClientRect().height / parseFloat(getComputedStyle(node).lineHeight))));
}
async function homeChecks(context, origin) {
  const page = await mainPage(context, origin);
  await page.locator('#lastSession .last-name').waitFor();
  await pageCheck(page, 'home ready while a synthetic background transcription is running', async () => {
    assert.equal(await page.locator('#recordButton').isEnabled(), true);
    const status = (await page.locator('#homeStatus').innerText()).split('\n');
    assert.equal(status[0], '已就绪');
    assert.deepEqual(status.slice(1), ['游戏窗口 · 示例游戏窗口（合成测试）', '麦克风'], 'ready lists what will be recorded');
    assert.equal(await page.locator('#homeStatus').evaluate(n => n.classList.contains('ready')), true);
    assert.equal(await page.locator('#statusSlot').isVisible(), false);
    // The running background job is shown where the last session sits, not as a blocker.
    assert.deepEqual(await page.locator('#lastSession .steps li').allInnerTexts(), ['已保存', '转写中', '待整理']);
    assert.equal(await page.locator('#lastSession .steps li.now').first().innerText(), '转写中');
    // Only the step in progress takes the width; the finished and the not-yet steps stay as narrow as their labels.
    const stepWidths = await page.locator('#lastSession .steps li').evaluateAll(items => items.map(item => item.getBoundingClientRect().width));
    assert.ok(stepWidths[1] > 2 * Math.max(stepWidths[0], stepWidths[2]), JSON.stringify(stepWidths));
    assert.equal(await page.locator('#queueBrief').innerText(), '1 段转写中', 'background work is summarised under 全部场次');
    assert.equal((await calls(page, 'start_recording')).length, 0);
  });
  await pageCheck(page, 'the whole record block is the Start button and darkens on hover', async () => {
    // 触发路径：用户把鼠标放在录制块下方的录制条件上点 → 也是开始录制；悬停时整块变深，表示可点。
    const status = await box(page, '#homeStatus');
    const hit = await page.evaluate(([x, y]) => document.elementFromPoint(x, y)?.closest('#recordButton')?.id || null,
      [status.x + status.width / 2, status.y + status.height / 2]);
    assert.equal(hit, 'recordButton', 'the readiness lines under the button are part of the button');
    const color = () => page.locator('#capturePanel').evaluate(node => getComputedStyle(node).backgroundColor);
    const idle = await color();
    await page.mouse.move(status.x + status.width / 2, status.y + status.height / 2);
    await page.waitForTimeout(200);
    const hovered = await color();
    assert.notEqual(hovered, idle, 'hover feedback on the record block');
    assert.equal(await page.locator('#recordButton').evaluate(node => getComputedStyle(node).cursor), 'pointer');
    await page.mouse.move(700, 500); await page.waitForTimeout(200);
    assert.equal(await color(), idle);
  });
  await pageCheck(page, '720×520 main window: full-height record block, the right column and the window buttons without overflow', async () => {
    await screen(page, 'home-720x520');
    await noHorizontalOverflow(page);
    assert.equal(await page.locator('#home').evaluate(n => n.scrollHeight <= n.clientHeight + 1), true, 'the home page does not scroll');
    assert.equal(await page.getByText('原话选中', { exact: true }).count(), 0); assert.equal(await page.getByText('窗口未打开', { exact: true }).count(), 0);
    for (const selector of ['#gameTabs .g.on', '#recordButton', '#lastSession', '#openLibrary', '#openInsight', '#insightBrief', '#winMin', '#winMax', '#winClose', '#methodButton', '#settingsButton']) await assertInsideViewport(page, selector);
    const [bar, min, max, close] = await Promise.all(['.tb', '#winMin', '#winMax', '#winClose'].map(selector => box(page, selector)));
    assert.ok(min.x < max.x && max.x < close.x, 'minimize, maximize, close from left to right');
    closeEnough(close.x + close.width, MAIN.width, 'close button sits at the right edge');
    closeEnough(min.y, 0, 'window buttons sit at the top edge');
    const [tile, column, tabs, last, cards, foot] = await Promise.all(['#capturePanel', '.col', '#gameTabs', '#lastSection', '#insightSection', '.foot'].map(selector => box(page, selector)));
    assert.ok(tabs.y >= bar.y + bar.height, 'game tabs sit below the title bar');
    assert.ok(tile.x + tile.width <= column.x, 'the record block sits left of the column');
    closeEnough(tile.y, column.y, 'record block and column share a top edge');
    closeEnough(tile.y + tile.height, column.y + column.height, 'the record block runs the full height');
    assert.ok(tabs.y + tabs.height <= last.y && last.y + last.height <= cards.y && cards.y + cards.height <= foot.y + 1, 'games, last session, cards and footer stack in order');
    await page.locator('#winMin').click(); await page.locator('#winMax').click(); await page.locator('#winClose').click();
    assert.deepEqual((await page.evaluate(() => window.__syntheticFixture.calls.map(call => call.method))).filter(name => name.startsWith('win_')), ['win_minimize', 'win_toggle_maximize', 'win_close']);
  });
  await pageCheck(page, 'each section title is the strongest text in its section; record title and each ready line never wrap', async () => {
    const numbers = await page.locator('.sec-title').evaluateAll(nodes => nodes.map(node => { const s = getComputedStyle(node); return [node.textContent, s.fontSize, s.fontWeight, s.fontFamily].join('|'); }));
    assert.deepEqual(numbers.map(n => n.split('|')[0]), ['上一场', '全部场次', '洞察']);
    assert.equal(new Set(numbers.map(n => n.split('|').slice(1).join('|'))).size, 1, 'the three titles share one style');
    for (const section of ['#lastSection', '#openLibrary', '#openInsight']) {
      const sizes = await page.locator(section).evaluate(root => { const title = root.querySelector('.sec-title'); const size = n => parseFloat(getComputedStyle(n).fontSize);
        return { title: size(title), others: [...root.querySelectorAll('*')].filter(n => !title.contains(n) && [...n.childNodes].some(c => c.nodeType === 3 && c.textContent.trim())).map(size) }; });
      assert.ok(sizes.others.every(size => size < sizes.title), `${section}: nothing outweighs its title ${JSON.stringify(sizes)}`);
    }
    assert.equal(await textLines(page, '#recordButtonText'), 1);
    assert.deepEqual(await lineBoxes(page, '#homeStatus span'), [1, 1, 1], '已就绪 and two lines, each cut rather than wrapped');
    const button = await box(page, '#recordButton'), status = await box(page, '#homeStatus'), tile = await box(page, '#capturePanel');
    assert.ok(status.y >= button.y + button.height - 1 && status.y + status.height <= tile.y + tile.height + 1, 'ready status sits under the record button, inside the block');
    return numbers;
  });
  await pageCheck(page, 'transcription not ready yet: recording stays available and the block says it can be transcribed later', async () => {
    // 用户 2026-10-24 定：没配好转写也能录，录完再补转写（模型或密钥缺失只是提示）。
    const notice = '本地模型未就绪 · 录完可补转写';
    try {
      await patchSnapshot(page, { readiness: { ...snapshot().readiness, notices: [{ code: 'LOCAL_MODEL_MISSING', message: notice }] } });
      await pollNow(page);
      assert.equal(await page.locator('#recordButton').isEnabled(), true);
      assert.deepEqual(await page.locator('#homeStatus span').allInnerTexts(), ['已就绪', '游戏窗口 · 示例游戏窗口（合成测试）', '麦克风', notice]);
      await screen(page, 'home-transcription-not-ready-720x520');
    } finally { await patchSnapshot(page, { readiness: snapshot().readiness }); await pollNow(page); }
  });
  await pageCheck(page, 'no microphone: recording picture and input only starts after one confirmation', async () => {
    // 用户 2026-10-24 定：远程访问等没有麦克风时也能录画面和操作，开录前确认一次。
    const notice = '没有麦克风 · 可只录画面和操作';
    try {
      await patchSnapshot(page, { readiness: { ...snapshot().readiness, notices: [{ code: 'MIC_UNAVAILABLE', message: notice }] } });
      await pollNow(page);
      assert.equal(await page.locator('#recordButton').isEnabled(), true);
      assert.deepEqual(await page.locator('#homeStatus span').allInnerTexts(), ['已就绪', '游戏窗口 · 示例游戏窗口（合成测试）', notice]);
      const before = (await calls(page, 'start_recording')).length;
      await page.locator('#recordButton').click();
      await page.locator('#actionDialog[open]').waitFor();
      assert.match(await page.locator('#actionBody').innerText(), /只会录下画面和操作记录/);
      assert.equal((await calls(page, 'start_recording')).length, before, 'nothing starts before the confirmation');
      await screen(page, 'home-no-microphone-confirm-720x520');
      await page.locator('#actionFooter button', { hasText: '只录画面和操作' }).click();
      await page.waitForFunction(count => window.__syntheticFixture.calls.filter(call => call.method === 'start_recording').length > count, before);
      assert.deepEqual((await calls(page, 'start_recording')).at(-1).args, [{ without_microphone: true }]);
    } finally { await patchSnapshot(page, { readiness: snapshot().readiness }); await pollNow(page); }
  });
  await pageCheck(page, 'game tabs: the current game is marked, others switch through select_preset, ＋ opens a new game', async () => {
    assert.deepEqual(await page.locator('#gameTabs [data-game]').evaluateAll(nodes => nodes.map(n => [n.dataset.game, n.classList.contains('on'), n.getAttribute('aria-current')])), [['synthetic-one', true, 'page'], ['synthetic-two', false, null]]);
    assert.equal(await page.locator('#gameTabs .g.on').innerText(), snapshot().config.game);
    assert.doesNotMatch(await page.locator('#recordButton').innerText(), new RegExp(snapshot().config.game), 'the game tab names the game; the record block does not repeat it');
    const order = await page.locator('#gameTabs [data-game]').evaluateAll(nodes => nodes.map(n => n.dataset.game));
    await clickGame(page, '[data-game="synthetic-two"]');
    await page.waitForFunction(() => document.querySelector('#gameTabs .g.on')?.dataset.game === 'synthetic-two');
    assert.deepEqual((await calls(page, 'select_preset')).map(call => call.args), [['synthetic-two']]);
    for (const where of ['#gameTabs > a[data-game]', '#gamesMoreMenu [data-game]']) { const ids = await page.locator(where).evaluateAll(nodes => nodes.map(n => n.dataset.game)); assert.deepEqual(ids, order.filter(id => ids.includes(id)), 'tab order is fixed and does not reorder on switching (tabs and 更多 each follow the game list)'); }
    await page.locator('#gameTabs .g.on').click(); assert.equal((await calls(page, 'select_preset')).length, 1, 'clicking the current game does nothing');
    await clickGame(page, '[data-game="synthetic-one"]');
    await page.waitForFunction(() => document.querySelector('#gameTabs .g.on')?.dataset.game === 'synthetic-one');
    await clickGame(page, '[data-game-add]'); await sheet(page).waitFor({ state: 'visible' });
    assert.equal(await page.locator('#sheetTitle').innerText(), '新建游戏');
    await closeSheet(page); assert.equal((await calls(page, 'save_preset')).length, 0);
    await page.locator('#gameTabs').evaluate(nav => { nav.scrollLeft = 0; }); // Playwright scrolled the clipped ＋ into view
  });
  await pageCheck(page, 'game tabs that do not fit the column fold into 更多 instead of being cut off', async () => {
    const clipped = await page.locator('#gameTabs').evaluate(nav => { nav.scrollLeft = 0; const area = nav.getBoundingClientRect(); return [...nav.querySelectorAll('a,button')].filter(el => { const r = el.getBoundingClientRect(); return r.right > area.right + 1 || r.left < area.left - 1; }).map(el => el.dataset.game || (el.hasAttribute('data-game-add') ? '＋' : el.textContent)); });
    const more = await page.locator('#gameTabs').getByText('更多').count();
    assert.ok(!clipped.length || more > 0, `game tabs cut off by the column without 更多: ${JSON.stringify(clipped)} (nav ${JSON.stringify(await box(page, '#gameTabs'))})`);
  });
  await check('with many long game names at 720 wide, nothing is cut off and the folded games and ＋ are reachable in 更多', async () => {
    const names = ['燕云十六声 · 开放世界主线', '逆水寒 · 手游版副本', '永劫无间 · 新手引导', '鸣潮 · 声骸系统'];
    const p = await mainPage(context, origin, snapshot({ presets: names.map((name, i) => ({ id: 'long-' + i, name, vault: 'D:\\synthetic-only\\long-' + i })), active_preset_id: 'long-0' }));
    try {
      const clipped = await p.locator('#gameTabs').evaluate(nav => { const area = nav.getBoundingClientRect(); return [...nav.querySelectorAll(':scope > a, :scope > .more > button')].filter(el => { const r = el.getBoundingClientRect(); return r.right > area.right + 1; }).map(el => el.textContent); });
      assert.deepEqual(clipped, [], 'every visible tab lies inside the column');
      assert.equal(await p.locator('#gamesMoreButton').isVisible(), true);
      await p.locator('#gamesMoreButton').click();
      assert.equal(await p.locator('#gamesMoreMenu').isVisible(), true);
      const folded = await p.locator('#gamesMoreMenu .item').allInnerTexts();
      assert.ok(folded.length >= 1, 'at least one game is folded');
      const visible = await p.locator('#gameTabs > a[data-game]').allInnerTexts();
      assert.deepEqual([...visible, ...folded.filter(text => !text.startsWith('＋'))], names, 'with the first game current, the tabs and then 更多 keep the game order');
      assert.ok((await p.locator('#gameTabs [data-game-add]').count()) === 1, '＋ stays reachable, as a tab or in the menu');
      await screen(p, 'home-games-more-720x520');
      // Resizing unfolds and refolds the same nodes: the order holds and the current game is never re-created.
      await p.evaluate(() => { window.__title = document.querySelector('#gameTabs .g.on'); });
      await p.setViewportSize({ width: 1900, height: 600 });
      await p.waitForFunction(() => document.querySelector('#gamesMore').classList.contains('hidden'));
      assert.deepEqual(await p.locator('#gameTabs > a[data-game]').allInnerTexts(), names, 'wide enough: every game is a tab again, in order');
      await p.setViewportSize(MAIN);
      await p.waitForFunction(() => !document.querySelector('#gamesMore').classList.contains('hidden'));
      assert.equal(await p.evaluate(() => window.__title === document.querySelector('#gameTabs .g.on') && window.__title.isConnected), true);
      await p.locator('#gamesMoreButton').click();
      await p.locator('#gamesMoreMenu [data-game="long-3"]').click();
      assert.deepEqual((await calls(p, 'select_preset')).at(-1).args, ['long-3']);
      assert.equal(await p.locator('#gamesMoreMenu').isVisible(), false, 'choosing a game closes the menu');
    } finally { await p.close(); }
  });
  const shownReasons = () => [...document.querySelectorAll('#blockers li span')].map(node => node.textContent);
  await pageCheck(page, 'alert: the record block greys out and counts the failed checks; the reasons and actions take the right column', async () => {
    const readyButton = await box(page, '#recordButton'), readyPanel = await box(page, '#capturePanel');
    try { for (const reason of ['未找到游戏窗口，请先打开游戏。', '云端密钥缺失，请重新配置。']) {
      await patchSnapshot(page, { readiness: { ready: false, checking: false, errors: [{ message: reason, step: 1 }] } });
      await page.waitForFunction(`(${shownReasons})().join('|') === ${JSON.stringify(reason)}`);
      await screen(page, 'home-alert-720x520');
      assert.equal(await page.locator('#recordButton').isEnabled(), false);
      assert.equal(await page.locator('#recordButtonText').innerText(), '暂不能录制');
      assert.equal(await page.locator('#homeStatus').innerText(), '1 项检查未通过\n处理右侧事项后重新检查');
      assert.equal(await page.locator('#statusSlot').isVisible(), true);
      assert.equal(await page.locator('#statusSlot #blockers').count(), 1);
      assert.deepEqual(await page.locator('#capturePanel').evaluate(n => [n.classList.contains('alerting'), n.classList.contains('off')]), [true, true]);
      assert.equal(await page.locator('#alertRecheck').isVisible(), true); assert.equal(await page.locator('#alertSettings').isVisible(), true);
      assert.equal(await page.locator('#insightSection').isVisible(), false, 'the library cards step aside for the reasons');
      assert.equal(await page.locator('#footDesk').isVisible(), true, 'the desk stays reachable from the footer');
      const reasonBox = await box(page, '#statusSlot'), panel = await box(page, '#capturePanel');
      assert.ok(reasonBox.x >= panel.x + panel.width, 'the alert sits beside the record block');
      const button = await box(page, '#recordButton');
      for (const key of ['x', 'y', 'width', 'height']) closeEnough(button[key], readyButton[key], `record button ${key} stays put`);
      for (const key of ['x', 'y', 'width', 'height']) closeEnough(panel[key], readyPanel[key], `record block ${key} stays put`);
      for (const selector of ['#alertRecheck', '#lastSession', '#settingsButton']) await assertInsideViewport(page, selector);
    }
    await page.locator('#footLibrary').click(); await page.locator('#footInsight').click();
    assert.deepEqual((await calls(page, 'open_desk')).map(call => call.args), [['sessions'], ['insight']]);
    await page.locator('#alertRecheck').click(); assert.equal((await calls(page, 'refresh_devices')).length, 1);
    } finally {
      await patchSnapshot(page, { readiness: snapshot().readiness });
      await page.waitForFunction(() => !document.querySelector('#recordButton').disabled);
    }
  });
  await pageCheck(page, 'alert settings action opens the tab that holds the failing setting', async () => {
    try {
      for (const [code, tab] of [['MICROPHONE_MISSING', '#tabGeneral'], ['WINDOW_MISSING', '#tabGame']]) {
        await patchSnapshot(page, { readiness: { ready: false, checking: false, errors: [{ code, message: '合成阻碍：' + code, step: 1 }] } });
        await page.waitForFunction(`(${shownReasons})().join('|') === ${JSON.stringify('合成阻碍：' + code)} && !document.querySelector('#alertSettings').classList.contains('hidden')`);
        await page.locator('#alertSettings').click(); await sheet(page).waitFor({ state: 'visible' });
        assert.equal(await page.locator(tab).evaluate(n => n.classList.contains('on')), true, code);
        await closeSheet(page);
      }
    } finally { await patchSnapshot(page, { readiness: snapshot().readiness }); await page.waitForFunction(() => !document.querySelector('#recordButton').disabled); }
  });
  for (const viewport of [MAIN, { width: 920, height: 1040 }]) {
    await pageCheck(page, `stable home geometry across wrapped error and checking states (${viewport.width})`, async () => {
      await page.setViewportSize(viewport);
      const selectors = ['#recordButton', '#settingsButton', '#gameTabs .g.on', '#capturePanel'];
      const baseline = Object.fromEntries(await Promise.all(selectors.map(async selector => [selector, await box(page, selector)])));
      const states = [
        { name: 'ready', readiness: snapshot().readiness },
        { name: 'one-line', readiness: { ready: false, checking: false, errors: [{ message: '麦克风未连接。' }] } },
        { name: 'two-lines', readiness: { ready: false, checking: false, errors: [{ message: '已选云端转写，但尚未保存本机 API Key。' }, { message: '保存位置当前不可写，请检查目录。' }] } },
        { name: 'many-lines', readiness: { ready: false, checking: false, errors: ['设置的游戏窗口尚未打开。', '所选麦克风未连接，请检查连接。', '尚未保存本机 API Key。', '保存位置当前不可写，请检查目录。', '这些内容全部来自合成测试。'].map(message => ({ message })) } },
        { name: 'one-long', readiness: { ready: false, checking: false, errors: [{ message: '录制引擎文件缺失，请恢复完整应用文件夹；这一条合成原因故意写得很长，用来确认放不下两行时会收起并提供查看全文，而不是在提示块里滚动或把下面的内容挤下去。为了在较宽的窗口里也放不下两行，这里再补一句同样来自合成测试的说明。' }] } },
        { name: 'checking', readiness: { ready: false, checking: true, errors: [] } },
        { name: 'ready-again', readiness: snapshot().readiness },
      ];
      const measured = [];
      try {
        for (const state of states) {
          await patchSnapshot(page, { readiness: state.readiness });
          const expected = state.readiness.errors.slice(0, 2).map(item => item.message).join('|');
          await page.waitForFunction(`(${shownReasons})().join('|') === ${JSON.stringify(expected)} && document.querySelector('#recordButton').disabled === ${!state.readiness.ready}` +
            (state.readiness.checking ? ` && document.querySelector('#homeStatus').textContent === '正在检查录制条件'` : ''));
          const current = Object.fromEntries(await Promise.all(selectors.map(async selector => [selector, await box(page, selector)])));
          measured.push({ state: state.name, bounds: current });
          if (state.name === 'many-lines') await screen(page, `home-errors-${viewport.width}x${viewport.height}`);
          // The record block, its button, the current game and 设置 never move with the reasons.
          for (const selector of selectors) for (const key of ['x', 'y', 'width', 'height']) closeEnough(current[selector][key], baseline[selector][key], `${state.name} ${selector}.${key}`);
          await assertInsideViewport(page, '#settingsButton');
          if (state.readiness.errors.length) {
            // The alert never scrolls: at most two reasons of at most two lines each, the rest behind one click.
            assert.ok(await page.locator('#statusSlot').evaluate(node => node.scrollHeight <= node.clientHeight + 1 && getComputedStyle(node).overflowY !== 'auto'), 'the alert does not scroll');
            assert.ok((await lineBoxes(page, '#blockers li span')).every(lines => lines <= 2), 'each reason in at most two lines');
            assert.ok(await page.locator('#blockers li').count() <= 2, 'at most two reasons at once');
            await assertInsideViewport(page, '#alertRecheck');
          }
          if (state.readiness.errors.length > 2 || state.name === 'one-long') {
            const errors = state.readiness.errors.map(item => item.message);
            assert.equal(await page.locator('#alertMore').innerText(), errors.length > 2 ? `全部 ${errors.length} 项` : '查看全文');
            await page.locator('#alertMore').click(); await page.locator('#actionDialog[open]').waitFor();
            assert.deepEqual(await page.locator('#actionBody .alert-list li').allInnerTexts(), errors, 'every reason is listed in full');
            await page.locator('#actionFooter button').first().click();
          } else assert.equal(await page.locator('#alertMore').isVisible(), false, `${state.name}: nothing more to show`);
        }
        return measured;
      } catch (error) { error.message += `\nmeasured: ${JSON.stringify(measured.map(m => ({ state: m.state, capturePanel: m.bounds['#capturePanel'] })))}`; throw error; }
      finally {
        await patchSnapshot(page, { readiness: snapshot().readiness });
        await page.waitForFunction(() => !document.querySelector('#recordButton').disabled);
      }
    });
  }
  await page.setViewportSize(MAIN);
  await pageCheck(page, 'finished last session shows its four problem types and a quote; the quote steps aside while alerting', async () => {
    const sessions = [completeSession(), ...snapshot().sessions];
    try {
      await patchSnapshot(page, { sessions }); await page.waitForFunction(() => document.querySelector('#lastSession .quote'));
      assert.match(await page.locator('#lastSession .last-name').innerText(), /^清河探索与初次止戈/);
      const created = new Date(completeSession().created);
      assert.equal(await page.locator('#lastSession .sec-title').innerText(), '上一场');
    assert.equal(await page.locator('#lastSession > .note').innerText(), `9月23日 周${'日一二三四五六'[created.getDay()]} 20:05 · 01:02:05`);
      // Only the four problem types are counted and drawn; 建议 is not a problem.
      assert.deepEqual(await page.locator('#lastSession .kleg span').allInnerTexts(), ['3 困惑', '2 阻碍', '1 操作成本']);
      assert.deepEqual(await page.locator('#lastSession .fp i').evaluateAll(nodes => nodes.map(n => [n.className, n.style.flex.split(' ')[0]])), [['k-confusion', '3'], ['k-obstacle', '2'], ['k-cost', '1']]);
      assert.match(await page.locator('#lastSession .quote').innerText(), /00:12:34 · 阻碍[\s\S]*这个入口很显眼但我没找到返回/);
      assert.equal(await page.locator('#sessionCount').innerText(), String(sessions.length));
      assert.equal(await page.locator('#insightCount').innerText(), '6');
      assert.match(await page.locator('#openInsight .note').innerText(), /^6 个 · 最新报告 \d+月\d+日$/);
      await screen(page, 'home-last-complete-720x520');
      const affected = { ...sessions[0], voice_notice: {source:'track',ranges:[{start:4,end:50}]} };
      await patchSnapshot(page, {sessions:[affected,...sessions.slice(1)]});
      await page.waitForFunction(() => document.querySelector('[data-last-review]')?.textContent.includes('无声'));
      await noHorizontalOverflow(page);
      await screen(page, 'home-last-mic-gap-720x520');
      for (const selector of ['#lastSession .quote', '[data-last-review]', '#openLibrary', '#openInsight', '#insightBrief']) await assertInsideViewport(page, selector);
      await page.locator('[data-last-review]').click(); assert.deepEqual((await calls(page, 'open_review')).at(-1).args, ['synthetic-complete']);
      await patchSnapshot(page, { readiness: { ready: false, checking: false, errors: [{ message: '麦克风未连接。' }] } });
      await page.waitForFunction(() => !document.querySelector('#lastSession .quote'));
      assert.equal(await page.locator('#lastSession .kleg').isVisible(), true, 'facts stay; only the quote steps aside');
      await screen(page, 'home-alert-last-complete-720x520');
      await patchSnapshot(page, { readiness: snapshot().readiness }); await page.waitForFunction(() => document.querySelector('#lastSession .quote'));
    } finally { await patchSnapshot(page, { sessions: snapshot().sessions, readiness: snapshot().readiness }); await page.waitForFunction(() => !document.querySelector('#lastSession .quote')); }
  });
  await pageCheck(page, 'untranscribed last session asks before transcribing; an unorganized one copies the hand-off', async () => {
    const base = snapshot().sessions;
    try {
      await patchSnapshot(page, { background_jobs: [], sessions: [{ ...base[0], state: '待转写' }, ...base.slice(1)] });
      await page.locator('[data-last-process]').waitFor();
      assert.equal(await page.locator('[data-last-process]').innerText(), '开始转写');
      await page.locator('[data-last-process]').click(); await page.locator('#actionDialog[open]').waitFor();
      assert.match(await page.locator('#actionBody').innerText(), /将上传这次的麦克风录音到 Qwen/);
      assert.match(await page.locator('#actionBody').innerText(), /恢复原任务，避免重复提交/);
      assert.equal((await calls(page, 'process_session')).length, 0, 'nothing starts before confirmation');
      await page.locator('#actionFooter button', { hasText: '开始整理' }).click();
      assert.deepEqual((await calls(page, 'process_session')).at(-1).args, ['synthetic-session-0']);
      await patchSnapshot(page, { sessions: [{ ...base[0], state: '可回看', preprocessing: { state: 'none' } }, ...base.slice(1)] });
      await page.locator('[data-copy-handoff]').waitFor();
      assert.deepEqual(await page.locator('#lastSession .steps li').allInnerTexts(), ['已保存', '已转写', '待整理']);
      await page.locator('[data-copy-handoff]').click();
      await page.waitForFunction(() => document.querySelector('#toast').classList.contains('show'));
      const copied = await page.evaluate(() => navigator.clipboard.readText());
      assert.match(copied, /场次文件夹：D:\\synthetic-only\\think-aloud-database\\synthetic-session-0/);
      assert.match(copied, /只整理这一场/);
      assert.equal(await page.locator('[data-last-review]').isEnabled(), true);
      for (const selector of ['[data-copy-handoff]', '#openLibrary', '#settingsButton']) await assertInsideViewport(page, selector);
      await screen(page, 'home-last-handoff-720x520');
    } finally { await patchSnapshot(page, { sessions: base, background_jobs: snapshot().background_jobs }); }
  });
  await pageCheck(page, '跑测直出 can be copied while the last session transcribes, straight to the clipboard', async () => {
    // Trigger path 1: right after recording, the designer copies one instruction for the agent and leaves.
    const base = snapshot().sessions;
    try {
      await patchSnapshot(page, { sessions: [{ ...base[0], state: '转写中' }, ...base.slice(1)] });
      await pollNow(page);
      await page.waitForFunction(() => document.querySelector('[data-copy-direct]') && !document.querySelector('[data-copy-handoff]'), null, { timeout: 8000 });
      assert.deepEqual(await page.locator('#lastSession .steps li').allInnerTexts(), ['已保存', '转写中', '待整理'], 'the organizing hand-off still waits for the transcript');
      await assertInsideViewport(page, '[data-copy-direct]');
      await screen(page, 'home-last-direct-720x520');
      await page.evaluate(() => navigator.clipboard.writeText(''));
      await page.locator('[data-copy-direct]').click();
      await page.waitForFunction(async () => (await navigator.clipboard.readText()).length > 0);
      assert.equal(await page.locator('#actionDialog').evaluate(n => n.open), false, 'no dialog stands between the click and the copy');
      const copied = await page.evaluate(() => navigator.clipboard.readText());
      assert.match(copied, /transcription-status "D:\\synthetic-only\\think-aloud-database\\synthetic-session-0"/);
      assert.doesNotMatch(copied, /公共表链接/);
      assert.match(copied, /think-aloud-judgments[\s\S]*think-aloud-export[\s\S]*不要问我/);
    } finally { await patchSnapshot(page, { sessions: base }); }
  });
  await pageCheck(page, 'all-sessions and insight cards open the desk window on the matching tab', async () => {
    assert.equal(await page.locator('#footDesk').isVisible(), false, 'without an alert the cards are the way in');
    await page.locator('#openLibrary').click(); await page.locator('#openInsight').click();
    assert.deepEqual((await calls(page, 'open_desk')).map(call => call.args).slice(-2), [['sessions'], ['insight']]);
    assert.equal(await page.locator('#sessionCount').innerText(), '14');
  });
  await pageCheck(page, 'an empty library invites the first recording and hides the library and insight cards', async () => {
    try {
      await patchSnapshot(page, { sessions: [], background_jobs: [] });
      await page.waitForFunction(() => document.querySelector('#lastSession .empty')?.textContent.startsWith('还没有记录'));
      assert.equal(await page.locator('#lastSession').innerText(), '还没有记录。点开始录制，边玩边说出你此刻的想法。');
      assert.equal(await page.locator('#openLibrary').isVisible(), false); assert.equal(await page.locator('#openInsight').isVisible(), false);
      await screen(page, 'home-empty-720x520');
    } finally { await patchSnapshot(page, { sessions: snapshot().sessions, background_jobs: snapshot().background_jobs }); await page.locator('#openLibrary').waitFor(); }
  });
  await pageCheck(page, 'recording keeps only the clock, the microphone gauge and a prompt; settings and game switching lock', async () => {
    const startsBefore = (await calls(page, 'start_recording')).length;
    try {
      await patchSnapshot(page, { activity: { kind: 'recording', busy: false, status: '录制中', active_id: 'synthetic-recording', elapsed_seconds: 84 }, readiness: { ready: false, checking: false, errors: [] } });
      await page.waitForFunction(() => document.querySelector('#capturePanel').classList.contains('recording'));
      assert.equal(await page.locator('#liveClock').isVisible(), true); assert.equal(await page.locator('#recordingTime').innerText(), '00:01:24');
      assert.equal(await page.locator('#liveGauges').isVisible(), true); assert.equal(await page.locator('#livePrompt').isVisible(), true);
      for (const hidden of ['#lastSection', '#openLibrary', '#openInsight', '#insightBrief', '#statusSlot']) assert.equal(await page.locator(hidden).isVisible(), false, hidden);
      assert.match(await page.locator('#livePrompt .live-title').innerText(), /^边玩边说出\s*你此刻的想法$/);
      assert.match(await page.locator('#liveSummary').innerText(), /只录游戏窗口/);
      assert.equal(await page.locator('#gameTabs [data-game],#gameTabs [data-game-add]').count(), 0, 'no game switching while recording');
      assert.equal(await page.locator('#gameTabs .g.on').innerText(), snapshot().config.game);
      assert.match(await page.locator('#gameTabs .lock').innerText(), /录制中不能切换/);
      assert.equal(await page.locator('#recordButtonText').innerText(), '结束录制'); assert.equal(await textLines(page, '#recordButtonText'), 1);
      assert.equal(await page.locator('#recordButton').isEnabled(), true);
      assert.equal(await page.locator('#settingsButton').isDisabled(), true);
      await page.evaluate(() => openSheet('settings')); assert.equal(await sheet(page).isVisible(), false, 'settings cannot open while recording');
      await noHorizontalOverflow(page);
      for (const selector of ['#recordButton', '#liveClock', '#microphoneMonitor', '#livePrompt']) await assertInsideViewport(page, selector);
      await screen(page, 'home-recording-720x520');
      // Path 1: the saved preference stays NVENC when this recording falls back.
      for (const [encoder, label] of [['nvenc', '硬件编码 · NVENC'], ['x264', '本场已回退到软件编码']]) {
        await page.evaluate(value => {
          const s = window.__syntheticFixture.snapshot;
          s.config.encoder = 'nvenc';
          s.activity.encoder = value;
        }, encoder);
        await pollNow(page);
        assert.equal(await page.locator('#homeStatus').innerText(), label);
        await assertInsideViewport(page, '#homeStatus');
        await assertInsideViewport(page, '#recordButton');
      }
      await page.evaluate(() => { window.__syntheticFixture.snapshot.config.encoder = 'x264'; });
      await page.locator('#recordButton').click(); assert.equal((await calls(page, 'stop_recording')).length, 1);
      assert.equal((await calls(page, 'start_recording')).length, startsBefore, 'the button stops while recording; it never starts');
    } finally {
      await patchSnapshot(page, { activity: snapshot().activity, readiness: snapshot().readiness });
      await page.waitForFunction(() => !document.querySelector('#capturePanel').classList.contains('recording') && !document.querySelector('#recordButton').disabled);
    }
    assert.equal(await page.locator('#lastSession').isVisible(), true); assert.equal(await page.locator('#liveGauges').isVisible(), false);
  });
  await pageCheck(page, 'quiet footer help; library folder access lives in game settings', async () => {
    assert.equal(await page.locator('.foot #methodButton').count(), 1); assert.equal(await page.locator('.foot #settingsButton').count(), 1);
    assert.equal(await page.locator('#openVault').isVisible(), false);
    await page.locator('#methodButton').click(); await page.locator('#actionDialog[open]').waitFor();
    assert.equal(await page.locator('#actionBody .method-card').count(), 4);
    await noHorizontalOverflow(page); await screen(page, 'method-dialog-720x520');
    // 触发路径：用户 → 记录方法 → 查看 skill 安装方法 → 只请求打开固定的安装说明页。
    await page.locator('#actionBody [data-open-skill-guide]').click();
    assert.deepEqual((await calls(page, 'open_skill_guide')).map(call => call.args), [[]]);
    await page.locator('#actionFooter button').first().click();
    await openSettings(page, 'game');
    await page.locator('#openVault').click();
    assert.deepEqual((await calls(page, 'open_folder')).map(call => call.args), [[]]);
    await closeSheet(page);
  });
  await pageCheck(page, 'long storage paths stay accessible without consuming home space', async () => {
    await page.setViewportSize({ width: 920, height: 1040 });
    const longPath = 'F:/synthetic-only/' + '很长的示例项目名称和归档位置/'.repeat(8) + 'think-aloud-database';
    const before = await box(page, '#capturePanel'), last = await box(page, '#lastSection');
    try {
      await patchSnapshot(page, { config: { ...snapshot().config, vault: longPath } }); await pollNow(page);
      assert.deepEqual(await box(page, '#capturePanel'), before); assert.deepEqual(await box(page, '#lastSection'), last);
      assert.equal(await page.getByText(longPath).count(), 0, 'the library path is not printed on the home page');
      await screen(page, 'home-920x1040');
      await page.setViewportSize(MAIN);
      await openSettings(page, 'game');
      assert.equal(await page.locator('#vault').inputValue(), longPath);
      assert.equal(await page.locator('#vault').getAttribute('readonly'), '');
      await page.locator('#vault').scrollIntoViewIfNeeded(); await assertInsideViewport(page, '#vault'); await assertInsideViewport(page, '#openVault');
      await assertInsideViewport(page, '#wizardCancel'); await noHorizontalOverflow(page);
      assert.ok(await page.locator('#wizardBody').evaluate(n => n.scrollWidth <= n.clientWidth + 1), 'settings body has no horizontal scroll');
      await screen(page, 'settings-long-path-720x520');
      await closeSheet(page);
    } finally { await patchSnapshot(page, { config: snapshot().config }); await page.setViewportSize(MAIN); }
  });
  await page.close();
}

// ---------------------------------------------------------------- settings sheet (游戏 | 通用)
async function settingsChecks(context, origin) {
  const page = await mainPage(context, origin);
  await pageCheck(page, 'out-of-box rows: 识别组件 downloads after a confirmation, 界面路径识别 enables and shows the rebuild command', async () => {
    await page.evaluate(() => { window.__syntheticFixture.layoutStatus = { available: true, catalog: true, enabled: false, current: false, ocr_ready: false,
      command: '& "D:\\synthetic-only\\app\\runtime\\python.exe" -B -X utf8 "D:\\synthetic-only\\app\\agent_cli.py" context-rebuild "D:\\synthetic-only\\think-aloud-database" --game "示例游戏 · 合成测试"' }; });
    await openSettings(page, 'game');
    await page.locator('#layoutField').waitFor({ state: 'visible' });
    assert.match(await page.locator('#layoutHint').innerText(), /识别组件/);
    assert.equal(await page.locator('#layoutRebuild').isVisible(), false);
    await page.locator('#enableLayout').click();
    await page.locator('#layoutRebuild').waitFor({ state: 'visible' });
    assert.equal(await page.locator('#enableLayout').isVisible(), false);
    assert.match(await page.locator('#layoutCommand').inputValue(), /context-rebuild/);
    assert.deepEqual((await calls(page, 'layout_action')).map(call => call.args[0]), ['status', 'enable']);
    await page.locator('#layoutField').scrollIntoViewIfNeeded(); await noHorizontalOverflow(page);
    await screen(page, 'settings-layout-720x520');
    await page.locator('#tabGeneral').click();
    assert.equal(await page.locator('#ocrStatus').innerText(), '未下载');
    await page.locator('#downloadOcr').scrollIntoViewIfNeeded(); await page.locator('#downloadOcr').click();
    assert.match(await page.locator('#actionDialog').innerText(), /files\.pythonhosted\.org/);
    assert.equal((await calls(page, 'ocr_action')).length, 0, 'nothing downloads before the confirmation');
    await page.locator('#actionFooter button', { hasText: '开始下载' }).click();
    await page.waitForFunction(() => window.__syntheticFixture.calls.some(call => call.method === 'ocr_action'));
    await pollNow(page);
    assert.equal(await page.locator('#ocrStatus').innerText(), '下载中');
    assert.equal(await page.locator('#downloadOcr').innerText(), '暂停下载');
    assert.equal(await page.locator('#ocrProgressArea').isVisible(), true);
    await page.locator('#ocrProgressArea').scrollIntoViewIfNeeded(); await noHorizontalOverflow(page);
    await screen(page, 'settings-ocr-720x520');
    await closeSheet(page);
  });
  await pageCheck(page, 'settings open on the current game; untouched settings offer only 关闭', async () => {
    await openSettings(page, 'game');
    assert.equal(await page.locator('#sheetTabs').isVisible(), true); assert.equal(await page.locator('#wizardSteps').isVisible(), false);
    assert.deepEqual(await page.locator('#gameSubtabs a').evaluateAll(nodes => nodes.map(n => [n.textContent, n.classList.contains('on')])), [['示例游戏 · 合成测试', true], ['另一个示例游戏', false], ['＋ 新游戏', false]]);
    assert.equal(await page.locator('#panelGame').isVisible(), true); assert.equal(await page.locator('#panelGeneral').isVisible(), false);
    for (const field of ['game-name', 'game-window', 'game-vocab', 'game-manual', 'game-vault']) assert.equal(await page.locator(`#panelGame [data-in="${field}"]`).isVisible(), true, field);
    assert.equal(await page.locator('#game').inputValue(), snapshot().config.game);
    assert.equal(await page.locator('#vault').inputValue(), snapshot().config.vault);
    assert.equal(await page.locator('#wizardCancel').innerText(), '关闭'); assert.equal(await page.locator('#wizardNext').isVisible(), false);
    assert.equal(await page.locator('#sheetMessage').innerText(), '');
    assert.equal(await page.locator('#settingsButton').evaluate(n => n.classList.contains('on')), true);
    await screen(page, 'settings-game-720x520');
    await page.locator('#tabGeneral').click();
    assert.equal(await page.locator('#panelGeneral').isVisible(), true); assert.equal(await page.locator('#gameSubtabs').isVisible(), false);
    for (const id of ['#mic', '#micAlert', '#source', '#preset', '#encoder', '#videoInsertion', '#recordInputs', '#providerTabs', '#language', '#hotwordFiles', '#libraryRoot', '#methodLink', '#updateGroup']) assert.equal(await page.locator(id).count(), 1, id);
    assert.equal(await page.locator('#updateGroup').isVisible(), true);
    await screen(page, 'settings-general-720x520');
    await closeSheet(page);
    assert.equal(await page.locator('#settingsButton').evaluate(n => n.classList.contains('on')), false);
  });
  await pageCheck(page, 'edits mark the sheet dirty and block switching tabs or games until saved or cancelled', async () => {
    await openSettings(page, 'game');
    await page.locator('#game').fill('不应持久化的修改');
    assert.equal(await page.locator('#sheetMessage').innerText(), '有未保存的修改');
    assert.equal(await page.locator('#wizardCancel').innerText(), '取消');
    assert.equal(await page.locator('#wizardNext').isVisible(), true); assert.equal(await page.locator('#wizardNext').innerText(), '保存');
    await page.locator('#tabGeneral').click();
    assert.equal(await page.locator('#tabGame').evaluate(n => n.classList.contains('on')), true, 'tab switch is refused');
    assert.match(await page.locator('#wizardError').innerText(), /请先保存或取消当前修改/);
    await page.locator('#gameSubtabs [data-sub-game="synthetic-two"]').click();
    assert.match(await page.locator('#wizardError').innerText(), /请先保存或取消当前修改，再切换游戏/);
    assert.equal((await calls(page, 'select_preset')).length, 0, 'switching game with unsaved edits never reaches the bridge');
    await page.locator('#gameSubtabs [data-sub-add]').click(); assert.equal(await page.locator('#sheetTitle').innerText(), '设置');
    await screen(page, 'settings-dirty-720x520');
    await page.keyboard.press('Escape'); await sheet(page).waitFor({ state: 'hidden' });
    await openSettings(page, 'game');
    assert.equal(await page.locator('#game').inputValue(), snapshot().config.game, 'cancel discards the draft');
    assert.equal(await page.locator('#wizardError').isVisible(), false);
    assert.equal((await calls(page, 'save_preset')).length, 0);
    await closeSheet(page);
  });
  await pageCheck(page, 'a clean sheet switches games through its sub-tabs and reopens on the new current game', async () => {
    await openSettings(page, 'game');
    await page.locator('#gameSubtabs [data-sub-game="synthetic-two"]').click();
    await page.waitForFunction(() => document.querySelector('#gameSubtabs .on')?.dataset.subGame === 'synthetic-two' && !document.querySelector('#sheet').classList.contains('hidden'));
    assert.deepEqual((await calls(page, 'select_preset')).map(call => call.args), [['synthetic-two']]);
    assert.equal(await page.locator('#game').inputValue(), '另一个示例游戏');
    await page.locator('#gameSubtabs [data-sub-game="synthetic-one"]').click();
    await page.waitForFunction(() => document.querySelector('#gameSubtabs .on')?.dataset.subGame === 'synthetic-one' && !document.querySelector('#sheet').classList.contains('hidden'));
    await page.locator('#gameSubtabs [data-sub-add]').click();
    assert.equal(await page.locator('#sheetTitle').innerText(), '新建游戏');
    await closeSheet(page);
  });
  await pageCheck(page, 'cancellation preserves settings and clears synthetic secret input', async () => {
    await openSettings(page, 'general');
    assert.equal(await page.locator('#cloudKey').inputValue(), '');
    assert.match(await page.locator('#cloudStatus').innerText(), /密钥已保存/);
    assert.equal(await page.locator('#cloudKey').getAttribute('type'), 'password');
    await page.locator('#cloudKey').fill('synthetic-not-a-real-key');
    assert.equal(await page.locator('#sheetMessage').innerText(), '有未保存的修改', 'a typed key is an unsaved change');
    await page.locator('#wizardCancel').click(); await sheet(page).waitFor({ state: 'hidden' });
    assert.equal(await page.locator('#cloudKey').inputValue(), '', 'closing clears the secret input');
    await openSettings(page, 'general');
    assert.equal(await page.locator('#cloudKey').inputValue(), '');
    assert.equal((await calls(page, 'save_cloud_key')).length, 0);
    assert.equal((await calls(page, 'save_preset')).length + (await calls(page, 'save_general')).length, 0);
    await closeSheet(page);
  });
  await pageCheck(page, 'Bailian console uses a native link action; general vocabulary accepts multiple files', async () => {
    await openSettings(page, 'general');
    assert.equal(await page.locator('#bailianConsole').getAttribute('href'), 'https://bailian.console.aliyun.com/cn-beijing/model/settings/api-key');
    assert.match(await page.locator('#cloudKeyHelp').innerText(), /顶部「模型」.*左侧栏最下方「API Key」/);
    await page.locator('#cloudControls').scrollIntoViewIfNeeded();
    await screen(page, 'settings-api-key-720x520');
    await page.getByRole('link', { name: '获取 API Key' }).click();
    assert.equal((await calls(page, 'open_bailian_console')).length, 1);
    assert.equal(await page.locator('#hotwordFiles .chip').count(), 1);
    await page.locator('#chooseHotwordFiles').click();
    await page.waitForFunction(() => document.querySelectorAll('#hotwordFiles .chip').length === 3);
    assert.match(await page.locator('#vocabularyCount').innerText(), /通用 3 份.*本游戏 0 份.*合并后 4 个词/);
    await page.locator('#chooseHotwordFiles').click();
    assert.equal(await page.locator('#hotwordFiles .chip').count(), 3, 'reimport does not duplicate selected files');
    assert.equal((await calls(page, 'choose_hotword_files')).length, 2);
    await page.locator('#dictionaryDownload').click(); assert.equal((await calls(page, 'open_dictionary_site')).length, 1);
    await screen(page, 'settings-vocabulary-720x520');
    await page.locator('#hotwordFiles [data-remove-vocabulary="synthetic-game"]').click();
    assert.equal(await page.locator('#hotwordFiles .chip').count(), 2);
    assert.equal((await calls(page, 'save_general')).length, 0, 'vocabulary changes stay in the draft');
    await closeSheet(page);
  });
  await pageCheck(page, 'game vocabulary is added to this game only; the general list is untouched', async () => {
    await openSettings(page, 'game');
    await page.locator('#chooseGameHotwordFiles').click();
    await page.waitForFunction(() => document.querySelectorAll('#gameHotwordFiles .chip').length === 2);
    assert.deepEqual(await page.locator('#gameHotwordFiles [data-remove-vocabulary]').evaluateAll(n => n.map(b => b.dataset.removeVocabulary)), ['synthetic-game', 'synthetic-characters']);
    assert.equal(await page.locator('#hotwordFiles .chip').count(), 1, 'general list keeps only the general file');
    assert.equal(await page.locator('#sheetMessage').innerText(), '有未保存的修改');
    await closeSheet(page);
  });
  await pageCheck(page, 'transcription uses exactly two accessible tabs with click and keyboard selection', async () => {
    await openSettings(page, 'general');
    assert.equal(await page.locator('#transcription_provider').count(), 0);
    assert.equal(await page.getByText('仅保存录制，稍后整理', { exact: true }).count(), 0);
    assert.equal(await page.locator('#providerTabs [role=tab]').count(), 2);
    assert.equal(await page.locator('#providerQwen').getAttribute('aria-selected'), 'true');
    await page.locator('#providerLocal').click();
    assert.equal(await page.locator('#localControls').isVisible(), true); assert.equal(await page.locator('#cloudControls').isVisible(), false);
    assert.equal(await page.locator('#providerLocal').getAttribute('aria-selected'), 'true');
    assert.equal(await page.locator('#providerLocal').getAttribute('tabindex'), '0');
    assert.equal(await page.locator('#providerQwen').getAttribute('tabindex'), '-1');
    await page.locator('#providerLocal').press('ArrowRight');
    assert.equal(await page.evaluate(() => document.activeElement.id), 'providerQwen');
    assert.equal(await page.locator('#cloudControls').isVisible(), true); assert.equal(await page.locator('#localControls').isVisible(), false);
    await page.locator('#providerQwen').press('ArrowLeft');
    assert.equal(await page.evaluate(() => document.activeElement.id), 'providerLocal');
    assert.equal(await page.locator('#localControls').isVisible(), true);
    await page.locator('#providerLocal').press('End');
    assert.equal(await page.evaluate(() => document.activeElement.id), 'providerQwen');
    await page.locator('#providerQwen').press('Home');
    assert.equal(await page.evaluate(() => document.activeElement.id), 'providerLocal');
    await screen(page, 'settings-local-tab-720x520');
    await page.locator('#providerQwen').click();
    assert.equal((await calls(page, 'save_general')).length, 0, 'changing tabs only changes the draft');
    await closeSheet(page);
  });
  await pageCheck(page, 'settings selects share one style and keep native keyboard selection', async () => {
    await openSettings(page, 'general');
    const styles = await page.locator('#mic,#source,#preset,#encoder,#language,#updateChannel').evaluateAll(nodes => nodes.map(node => { const s = getComputedStyle(node); return [s.paddingLeft, s.paddingRight, s.height, s.borderRadius, s.appearance, s.backgroundColor, s.color].join('|'); }));
    assert.equal(new Set(styles).size, 1, JSON.stringify(styles));
    await page.locator('#language').focus(); await page.keyboard.press('ArrowDown');
    assert.equal(await page.locator('#language').inputValue(), 'en');
    assert.equal(await page.locator('#sheetMessage').innerText(), '有未保存的修改');
    await closeSheet(page);
  });
  await pageCheck(page, 'settings body scrolls independently; footer stays visible at minimum size', async () => {
    await openSettings(page, 'general');
    await unchangedBounds(page, '.sheet-foot', async () => {
      const metrics = await page.locator('#wizardBody').evaluate(node => { node.scrollTop = node.scrollHeight; return { scroll: node.scrollTop, height: node.clientHeight }; });
      assert.ok(metrics.scroll > 0 && metrics.height > 60, 'settings body must scroll');
    });
    await assertInsideViewport(page, '.sheet-foot'); await assertInsideViewport(page, '#wizardCancel');
    await page.locator('#language').selectOption('ja');
    await assertInsideViewport(page, '#wizardNext');
    await noHorizontalOverflow(page);
    assert.ok(await page.locator('#sheet').evaluate(n => n.scrollWidth <= n.clientWidth + 1));
    await screen(page, 'settings-general-scrolled-720x520');
    await closeSheet(page);
  });
  await pageCheck(page, 'saving the game tab sends only game fields; saving the general tab sends only shared fields; the key follows a successful save', async () => {
    await openSettings(page, 'game');
    await page.locator('#game').fill('改名后的示例游戏');
    await page.locator('#wizardNext').click();
    await page.waitForFunction(() => document.querySelector('#wizardCancel').textContent === '关闭');
    const game = (await calls(page, 'save_preset')).at(-1);
    assert.equal(game.args[1], 'synthetic-one', 'game settings edit the current game');
    assert.deepEqual(Object.keys(game.args[0]).filter(key => !GAME_PAYLOAD_KEYS.includes(key)), [], JSON.stringify(game.args[0]));
    assert.equal(game.args[0].name, '改名后的示例游戏'); assert.equal(game.args[0].window, 'synthetic-window');
    assert.deepEqual(game.args[0].game_hotword_files, []);
    assert.equal((await calls(page, 'save_general')).length, 0);
    assert.equal(await sheet(page).isVisible(), true, 'saving keeps the settings open');
    await page.locator('#tabGeneral').click();
    assert.equal(await page.locator('#encoder').inputValue(), 'nvenc');
    await page.locator('#encoder').selectOption('x264');
    assert.equal(await page.locator('#micAlert').inputValue(), 'sound');
    assert.equal(await page.locator('#videoInsertion').inputValue(), 'auto');
    await page.locator('#micAlert').selectOption('window');
    await page.locator('#videoInsertion').selectOption('manual');
    await page.locator('#language').selectOption('en'); await page.locator('#cloudKey').fill('synthetic-new-key');
    await page.evaluate(() => { window.__syntheticFixture.saveFailure = '合成测试：保存失败。'; });
    await page.locator('#wizardNext').click();
    await page.waitForFunction(() => document.querySelector('#wizardError').textContent.includes('合成测试：保存失败。'));
    assert.equal((await calls(page, 'save_cloud_key')).length, 0, 'no key is stored when settings were not saved');
    assert.equal(await page.locator('#cloudKey').inputValue(), 'synthetic-new-key', 'a failed save keeps the draft');
    await page.evaluate(() => { window.__syntheticFixture.saveFailure = ''; });
    await page.locator('#wizardNext').click();
    await page.waitForFunction(() => document.querySelector('#wizardCancel').textContent === '关闭');
    const general = (await calls(page, 'save_general')).at(-1);
    assert.deepEqual(Object.keys(general.args[0]).filter(key => !GENERAL_PAYLOAD_KEYS.includes(key)), [], JSON.stringify(general.args[0]));
    assert.equal(general.args[0].encoder, 'x264');
    assert.equal(general.args[0].mic_alert, 'window');
    assert.equal(general.args[0].video_insertion, 'manual');
    assert.equal(general.args[0].language, 'en'); assert.deepEqual(general.args[0].general_hotword_files.map(file => file.id), ['synthetic-reference']);
    const order = await page.evaluate(() => window.__syntheticFixture.calls.map(call => call.method).filter(name => ['save_general', 'save_cloud_key'].includes(name)));
    assert.deepEqual(order.slice(-2), ['save_general', 'save_cloud_key'], 'the key is saved only after the settings were saved');
    assert.deepEqual((await calls(page, 'save_cloud_key')).at(-1).args, ['synthetic-new-key']);
    assert.equal(await page.locator('#cloudKey').inputValue(), '');
    await closeSheet(page);
  });
  await page.close();
  await check('deleting a game: confirmation, data folder kept by default, name repeated for data, one request per double click', async () => {
    const p = await mainPage(context, origin);
    try {
      await clickGame(p, '[data-game-add]'); await sheet(p).waitFor({ state: 'visible' });
      assert.equal(await p.locator('#deleteGame').isVisible(), false, 'the setup wizards never offer deleting'); await closeSheet(p);
      await openSettings(p, 'game');
      assert.equal(await p.locator('#deleteGame').isVisible(), true);
      await p.locator('#deleteGame').click(); await p.locator('#actionDialog[open]').waitFor();
      assert.match(await p.locator('#actionTitle').innerText(), /删除游戏“示例游戏 · 合成测试”/);
      assert.match(await p.locator('#actionBody').innerText(), /资料文件夹默认保留/);
      assert.equal(await p.locator('#deleteData').isChecked(), false, 'deleting the data folder is off by default');
      const button = p.locator('#actionFooter button.danger');
      assert.equal(await button.innerText(), '删除游戏'); assert.equal(await button.isEnabled(), true);
      await p.locator('#deleteData').check();
      assert.equal(await button.innerText(), '删除游戏和资料'); assert.equal(await button.isDisabled(), true, 'the name must be repeated first');
      await p.locator('#deleteConfirmName').fill('示例游戏'); assert.equal(await button.isDisabled(), true);
      await p.locator('#deleteConfirmName').fill('示例游戏 · 合成测试'); assert.equal(await button.isEnabled(), true);
      await screen(p, 'settings-delete-game-720x520');
      await p.locator('#deleteData').uncheck(); assert.equal(await button.innerText(), '删除游戏');
      await button.dblclick();
      await p.waitForFunction(() => !document.querySelector('#actionDialog').open);
      const deleted = await calls(p, 'delete_preset');
      assert.equal(deleted.length, 1, 'a double click sends one request');
      assert.deepEqual(deleted[0].args, ['synthetic-one', { delete_data: false, confirm_name: '' }]);
      assert.equal(await sheet(p).isVisible(), false);
      await p.waitForFunction(() => !document.querySelector('#gameTabs [data-game="synthetic-one"]'));
      assert.match(await p.locator('#toast').innerText(), /资料文件夹保留在原处/);
    } finally { await p.close(); }
  });
  // The 录制范围 / display choice: whole-display recording keeps its display with the shared settings.
  await check('whole-display recording: the display is a shared choice in 通用 and a changed display is saved', async () => {
    const state = snapshot({ device_inventory: { id: 'synthetic-displays', state: 'succeeded' } });
    Object.assign(state.config, { source: '整个显示器', record_inputs: false });
    state.devices.monitor = [{ itemName: '示例显示器（合成测试）', itemValue: 'synthetic-display', itemEnabled: true }, { itemName: '第二显示器（合成测试）', itemValue: 'synthetic-display-2', itemEnabled: true }];
    const p = await mainPage(context, origin, state);
    try {
      await openSettings(p, 'game');
      assert.equal(await p.locator('#targetCards [data-pick]').isVisible(), true, 'the window that counts as the game is still chosen here');
      assert.equal(await p.locator('#targetMonitorNote').isVisible(), true);
      await screen(p, 'settings-game-whole-display-720x520');
      assert.equal(await p.locator('#refreshDevices').isVisible(), true);
      await closeSheet(p); await openSettings(p, 'general');
      assert.equal(await p.locator('#monitor').isVisible(), true);
      await p.locator('#monitor').selectOption('synthetic-display-2');
      assert.equal(await p.locator('#sheetMessage').innerText(), '有未保存的修改');
      await p.locator('#wizardNext').click();
      await p.waitForFunction(() => document.querySelector('#wizardCancel').textContent === '关闭' || !document.querySelector('#wizardError').classList.contains('hidden'));
      const saved = [...(await calls(p, 'save_preset')).map(call => call.args[0].monitor), ...(await calls(p, 'save_general')).map(call => call.args[0].monitor)];
      assert.ok(saved.includes('synthetic-display-2'), `the changed display reaches a save call; save_preset payload keys: ${JSON.stringify((await calls(p, 'save_preset')).map(call => Object.keys(call.args[0])))}, save_general calls: ${(await calls(p, 'save_general')).length}, sheet message after save: ${JSON.stringify(await p.locator('#sheetMessage').innerText())}`);
    } finally { await p.close(); }
  });
}

// ---------------------------------------------------------------- new game wizard ('new': 游戏与窗口 → 保存位置)
async function newGameChecks(context, origin) {
  const page = await mainPage(context, origin);
  await pageCheck(page, 'new game has two steps; detected windows require no manual refresh; polling keeps focus', async () => {
    await clickGame(page, '[data-game-add]'); await sheet(page).waitFor({ state: 'visible' });
    assert.equal(await page.locator('#sheetTitle').innerText(), '新建游戏');
    assert.deepEqual(await stepLabels(page), [{ text: '游戏与窗口', on: true }, { text: '保存位置', on: false }]);
    assert.equal(await page.locator('#sheetTabs').isVisible(), false); assert.equal(await page.locator('#gameSubtabs').isVisible(), false);
    assert.equal(await page.locator('#panelGame').isVisible(), true); assert.equal(await page.locator('#panelGeneral').isVisible(), false);
    assert.equal(await page.locator('#panelMethod').isVisible(), false, 'the recording method is only part of the first launch');
    assert.equal(await page.locator('[data-in="game-vault"]').isVisible(), false);
    assert.equal(await page.locator('#game').inputValue(), '');
    assert.equal(await page.locator('#target option[value="synthetic-window"]').count(), 1);
    assert.equal((await calls(page, 'refresh_devices')).length, 0);
    assert.equal(await page.evaluate(() => store.draft.mic), 'synthetic-mic', 'a new game reuses the shared microphone');
    assert.equal(await page.evaluate(() => store.draft.transcription_provider), 'qwen', 'a new game reuses the shared transcription');
    assert.equal(await page.locator('#gameHotwordFiles .chip').count(), 0, 'a new game starts without game vocabulary');
    assert.equal(await page.locator('#wizardBack').isVisible(), false); assert.equal(await page.locator('#wizardNext').innerText(), '下一步');
    await page.locator('#game').fill('未保存的合成预设');
    const polls = await page.evaluate(() => window.__syntheticFixture.polls);
    await page.waitForFunction(before => window.__syntheticFixture.polls > before, polls);
    assert.equal(await page.evaluate(() => document.activeElement.id), 'game', 'polling preserves the name caret');
    await page.locator('#target').focus();
    const laterPolls = await page.evaluate(() => window.__syntheticFixture.polls);
    await page.waitForFunction(before => window.__syntheticFixture.polls > before, laterPolls);
    assert.equal(await page.evaluate(() => document.activeElement.id), 'target', 'polling does not steal focus back to the name field');
    await screen(page, 'new-game-720x520');
    await page.locator('#wizardNext').click();
    assert.equal(await page.locator('#wizardError').innerText(), '请选择游戏窗口。'); assert.equal((await stepLabels(page))[0].on, true);
    await page.locator('#target').selectOption('synthetic-window');
    await page.locator('#wizardNext').click();
    assert.deepEqual(await stepLabels(page), [{ text: '游戏与窗口', on: false }, { text: '保存位置', on: true }]);
    for (const field of ['game-name', 'game-window', 'game-vocab', 'game-manual']) assert.equal(await page.locator(`[data-in="${field}"]`).isVisible(), false, field);
    assert.equal(await page.locator('#vault').inputValue(), 'D:\\synthetic-only\\未保存的合成预设', 'the default location is 总库\\游戏名');
    assert.equal(await page.locator('#wizardNext').innerText(), '创建游戏'); assert.equal(await page.locator('#wizardBack').isVisible(), true);
    await screen(page, 'new-game-location-720x520');
    await page.locator('#wizardBack').click(); assert.equal(await page.locator('#game').inputValue(), '未保存的合成预设');
    await page.locator('#wizardCancel').click(); await sheet(page).waitFor({ state: 'hidden' });
    assert.equal((await calls(page, 'save_preset')).length, 0);
    assert.equal(await page.locator('#gameTabs .g.on').innerText(), snapshot().config.game);
  });
  await pageCheck(page, 'creating a game saves only game fields as a new preset', async () => {
    await clickGame(page, '[data-game-add]'); await sheet(page).waitFor({ state: 'visible' });
    await page.locator('#game').fill('合成新游戏'); await page.locator('#target').selectOption('synthetic-window');
    await page.locator('#wizardNext').click(); await page.locator('#chooseVault').click();
    assert.equal(await page.locator('#vault').inputValue(), 'D:\\synthetic-only\\chosen-folder');
    await page.locator('#wizardNext').click(); await sheet(page).waitFor({ state: 'hidden' });
    const saved = (await calls(page, 'save_preset')).at(-1);
    assert.equal(saved.args[1], null, 'a new game never overwrites an existing preset');
    assert.deepEqual(Object.keys(saved.args[0]).filter(key => !GAME_PAYLOAD_KEYS.includes(key)), [], JSON.stringify(saved.args[0]));
    assert.equal(saved.args[0].vault, 'D:\\synthetic-only\\chosen-folder');
    assert.equal((await calls(page, 'save_cloud_key')).length, 0);
  });
  await pageCheck(page, 'a playtest game takes an existing game name, its own folder and a target', async () => {
    await clickGame(page, '[data-game-add]'); await sheet(page).waitFor({ state: 'visible' });
    for (const field of ['game-playtest-of', 'game-playtest-target']) assert.equal(await page.locator(`[data-in="${field}"]`).isVisible(), false, field);
    await page.locator('#playtestOn').check();
    for (const field of ['game-name', 'game-vocab', 'game-manual']) assert.equal(await page.locator(`[data-in="${field}"]`).isVisible(), false, field);
    assert.equal(await page.locator('#playtestOf').inputValue(), '示例游戏 · 合成测试', 'the first existing game is proposed');
    assert.deepEqual(await page.locator('#playtestOf option').allInnerTexts(), ['示例游戏 · 合成测试', '另一个示例游戏']);
    await page.locator('#playtestTarget').fill('合成跑测目标'); await page.locator('#target').selectOption('synthetic-window');
    await screen(page, 'new-game-playtest-720x520');
    await page.locator('#wizardNext').click();
    assert.equal(await page.locator('#vault').inputValue(), 'D:\\synthetic-only\\示例游戏 · 合成测试 跑测验收', 'a folder of its own, not the base game folder');
    await page.locator('#wizardNext').click(); await sheet(page).waitFor({ state: 'hidden' });
    const saved = (await calls(page, 'save_preset')).at(-1).args[0];
    assert.deepEqual([saved.game, saved.playtest_of, saved.playtest_target], ['示例游戏 · 合成测试', '示例游戏 · 合成测试', '合成跑测目标']);
    await clickGame(page, '[data-game-add]'); await sheet(page).waitFor({ state: 'visible' });
    await page.locator('#playtestOn').check(); await page.locator('#playtestOn').uncheck();
    assert.equal(await page.locator('[data-in="game-name"]').isVisible(), true); assert.equal(await page.locator('#game').inputValue(), '');
    assert.equal(await page.evaluate(() => store.draft.playtest_of), '');
    await page.locator('#wizardCancel').click(); await sheet(page).waitFor({ state: 'hidden' });
  });
  await pageCheck(page, 'the game window is chosen in a window of its own and shown here as one picture', async () => {
    await clickGame(page, '[data-game-add]'); await sheet(page).waitFor({ state: 'visible' });
    await page.locator('#targetCards [data-pick]').click();
    assert.deepEqual((await calls(page, 'open_capture_picker')).at(-1).args, ['window', '']);
    // The chooser read the windows a moment later: the title moved on, class and program did not.
    const listed = await page.evaluate(() => store.snapshot.devices.window[0].itemValue);
    await page.evaluate(value => window.capturePicked('window', value), listed);
    assert.equal(await page.evaluate(() => store.draft.window), listed);
    await page.locator('#targetCards .window-card img').waitFor({ state: 'visible' });
    assert.equal(await page.locator('#targetCards .window-card').count(), 1);
    await screen(page, 'new-game-window-cards-720x520');
    await page.locator('#wizardCancel').click(); await sheet(page).waitFor({ state: 'hidden' });
  });
  await page.close();
}

// ---------------------------------------------------------------- first launch ('first': 记录方法 → 准备分析 → 设备与转写 → 游戏与窗口 → 保存位置)
function firstSnapshot(overrides = {}) {
  const state = snapshot({ presets: [], active_preset_id: null, sessions: [], background_jobs: [], capabilities: { cloud_key: false },
    readiness: { ready: false, checking: false, errors: [{ message: '请先完成设置' }] },
    default_vault: { path: 'D:\\synthetic-only\\think-aloud-database', requires_confirmation: true, is_directory: true }, ...overrides });
  state.config = { configured: false, game: '', vault: '', hotword_files: [], general_hotword_files: [], game_hotword_files: [], transcription_provider: '' };
  return state;
}
async function firstUseChecks(context, origin) {
  const page = await mainPage(context, origin, firstSnapshot());
  await sheet(page).waitFor({ state: 'visible' });
  await check('first launch automatically opens the five-step setup, starting with the recording method', async () => {
    assert.equal(await page.locator('#sheetTitle').innerText(), '开始使用');
    assert.deepEqual(await stepLabels(page), [{ text: '记录方法', on: true }, { text: '准备分析', on: false }, { text: '设备与转写', on: false }, { text: '游戏与窗口', on: false }, { text: '保存位置', on: false }]);
    assert.equal(await page.locator('#sheetTabs').isVisible(), false);
    assert.equal(await page.locator('.method-card:visible').count(), 4);
    const lead = await box(page, '#methodContent .method-part:first-child .method-lead'), grid = await box(page, '#methodContent .method-grid');
    assert.ok(lead.x + lead.width <= grid.x || lead.y < grid.y, 'core method precedes all examples and supporting copy');
    assert.equal(await page.locator('#panelMethod [data-open-skill-guide]').isVisible(), true, 'first launch also points at the skill install guide');
    assert.equal(await page.locator('#wizardNext').innerText(), '开始设置'); assert.equal(await page.locator('#wizardBack').isVisible(), false);
    await screen(page, 'first-method-720x520');
  });
  await check('准备分析: nothing happens until the button; one click starts the OCR download and installs the skills; 燕云 is ticked by default', async () => {
    await page.locator('#wizardNext').click();
    assert.equal((await stepLabels(page))[1].on, true); assert.equal(await page.locator('#panelPrepare').isVisible(), true);
    assert.equal(await page.locator('#prepareYanyun').isChecked(), true);
    assert.match(await page.locator('#panelPrepare').innerText(), /识别规则需要每款游戏单独定制/);
    assert.equal((await calls(page, 'ocr_action')).length + (await calls(page, 'install_skills')).length, 0);
    await page.locator('#panelPrepare [data-open-layout-guide]').click();
    assert.deepEqual((await calls(page, 'open_layout_guide')).map(call => call.args), [[]]);
    await page.locator('#prepareAnalysis').click();
    await page.waitForFunction(() => window.__syntheticFixture.calls.some(call => call.method === 'install_skills'));
    assert.deepEqual((await calls(page, 'ocr_action')).map(call => call.args), [['download']]);
    await page.locator('#prepareResults').waitFor({ state: 'visible' });
    assert.match(await page.locator('#prepareResults').innerText(), /think-aloud-insight：已更新（旧版本已备份）/);
    await pollNow(page); assert.match(await page.locator('#prepareStatus').innerText(), /识别组件下载中/);
    await noHorizontalOverflow(page); await screen(page, 'first-prepare-720x520');
    await page.locator('#prepareYanyun').uncheck(); // this walk-through names its own game; the ticked path is checked below
    assert.equal((await calls(page, 'save_preset')).length, 0);
  });
  await check('device and transcription step: shared settings only, validated before moving on', async () => {
    await page.locator('#wizardNext').click();
    assert.equal((await stepLabels(page))[2].on, true);
    assert.equal(await page.locator('#panelGeneral').isVisible(), true); assert.equal(await page.locator('#panelGame').isVisible(), false);
    for (const id of ['#libraryRoot', '#updateGroup', '#methodLink']) assert.equal(await page.locator(id).isVisible(), false, `${id} belongs to 设置 only`);
    assert.equal(await page.locator('#mic').isVisible(), true);
    await page.locator('#wizardNext').click();
    assert.equal(await page.locator('#wizardError').innerText(), '请选择麦克风。'); assert.equal((await stepLabels(page))[2].on, true);
    await page.locator('#mic').selectOption('synthetic-mic');
    assert.equal(await page.locator('#providerLocal').getAttribute('aria-selected'), 'true', 'local transcription is the default; nothing is uploaded unless chosen');
    await page.locator('#providerQwen').click(); await page.locator('#cloudKey').fill('synthetic-first-key');
    await screen(page, 'first-devices-720x520');
    await page.locator('#wizardNext').click();
    assert.equal((await stepLabels(page))[3].on, true);
  });
  await check('first-run setup visibly selects the bundled UI/UX words; preview is read-only and removable', async () => {
    await page.locator('#wizardBack').click(); // the shared vocabulary sits on 设备与转写
    const chip = page.locator('[data-view-vocabulary="bundled-uiux-browser-fixture"]');
    assert.equal(await chip.isVisible(), true, 'the bundled vocabulary is visible in the setup');
    await chip.click(); await page.locator('#actionDialog[open]').waitFor();
    assert.equal(await page.locator('.vocabulary-words li').count(), bundledWords.length);
    assert.match(await page.locator('#actionBody').innerText(), /心智模型/);
    assert.equal(await page.locator('#actionBody input,#actionBody textarea,#actionBody [contenteditable]').count(), 0, 'preview is read-only');
    assert.equal((await calls(page, 'save_preset')).length, 0);
    await screen(page, 'first-vocabulary-preview-720x520');
    await page.locator('#actionFooter button').first().click();
    assert.equal(await sheet(page).isVisible(), true, 'closing the preview returns to the setup');
  });
  await check('first-run setup presents the bundled UI/UX words as shared vocabulary, not as this game\'s', async () => {
    const field = await page.locator('[data-view-vocabulary="bundled-uiux-browser-fixture"]').evaluate(node => {
      const container = node.closest('[data-in]'); return { field: container?.dataset.in, label: container?.querySelector('label')?.textContent, hint: container?.querySelector('.hint')?.textContent };
    });
    assert.equal(field.field, 'general-vocab', `bundled UI/UX vocabulary is listed under ${JSON.stringify(field)}`);
    await page.locator('#wizardNext').click(); assert.equal((await stepLabels(page))[3].on, true);
  });
  await check('game step validates the name and window; the location step requires confirming an existing library', async () => {
    await page.locator('#wizardNext').click();
    assert.equal(await page.locator('#wizardError').innerText(), '请填写游戏名称。');
    await page.locator('#game').fill('首次合成游戏'); await page.locator('#target').selectOption('synthetic-window');
    await page.locator('#wizardNext').click();
    assert.equal((await stepLabels(page))[4].on, true);
    assert.equal(await page.locator('#vault').inputValue(), 'D:\\synthetic-only\\think-aloud-database');
    assert.equal(await page.locator('#wizardNext').innerText(), '开始使用');
    assert.equal(await page.locator('#reuseVaultNotice').isVisible(), true);
    assert.match(await page.locator('#reuseVaultMessage').innerText(), /发现已有同名资料库/);
    assert.equal(await page.locator('#wizardNext').isDisabled(), true, 'an existing library is never reused silently');
    await screen(page, 'first-location-720x520');
    await page.locator('#reuseVault').click();
    assert.equal(await page.locator('#wizardNext').isEnabled(), true);
    assert.match(await page.locator('#reuseVaultMessage').innerText(), /将使用已有资料库/);
  });
  await check('finishing saves the full first preset, then the key; a failed save stores no key', async () => {
    await page.evaluate(() => { window.__syntheticFixture.saveFailure = '合成测试：首次保存失败。'; });
    await page.locator('#wizardNext').click();
    await page.waitForFunction(() => document.querySelector('#wizardError').textContent.includes('合成测试：首次保存失败。'));
    assert.equal((await calls(page, 'save_cloud_key')).length, 0); assert.equal(await sheet(page).isVisible(), true);
    await page.evaluate(() => { window.__syntheticFixture.saveFailure = ''; });
    await page.locator('#wizardNext').click(); await sheet(page).waitFor({ state: 'hidden' });
    const saved = (await calls(page, 'save_preset')).at(-1);
    assert.equal(saved.args[1], null);
    assert.equal(saved.args[0].game, '首次合成游戏'); assert.equal(saved.args[0].mic, 'synthetic-mic'); assert.equal(saved.args[0].transcription_provider, 'qwen');
    assert.equal(saved.args[0].confirmed_vault, 'D:\\synthetic-only\\think-aloud-database');
    assert.deepEqual(saved.args[0].hotword_files.map(file => file.id), ['bundled-uiux-browser-fixture']);
    assert.deepEqual(saved.args[0].general_hotword_files.map(file => file.id), ['bundled-uiux-browser-fixture'], 'the first setup saves its shared vocabulary as general');
    const order = await page.evaluate(() => window.__syntheticFixture.calls.map(call => call.method).filter(name => ['save_preset', 'save_cloud_key'].includes(name)));
    assert.deepEqual(order, ['save_preset', 'save_preset', 'save_cloud_key']);
    assert.deepEqual((await calls(page, 'save_cloud_key')).at(-1).args, ['synthetic-first-key']);
  });
  await page.close();
  await check('with 燕云十六声 ticked, the first game is named for it, uses the sibling library and gets its rules after saving', async () => {
    const p = await mainPage(context, origin, firstSnapshot());
    try {
      await sheet(p).waitFor({ state: 'visible' });
      await p.locator('#wizardNext').click(); await p.locator('#wizardNext').click();
      await p.locator('#mic').selectOption('synthetic-mic'); await p.locator('#wizardNext').click();
      assert.equal(await p.locator('#game').inputValue(), '燕云十六声');
      await p.locator('#target').selectOption('synthetic-window'); await p.locator('#wizardNext').click();
      assert.equal(await p.locator('#vault').inputValue(), 'D:\\synthetic-only\\think-aloud-database');
      await p.locator('#reuseVault').click(); await p.locator('#wizardNext').click(); await sheet(p).waitFor({ state: 'hidden' });
      assert.equal((await calls(p, 'save_preset')).at(-1).args[0].game, '燕云十六声');
      const order = await p.evaluate(() => window.__syntheticFixture.calls.map(call => call.method).filter(name => ['save_preset', 'layout_action'].includes(name)));
      assert.deepEqual(order, ['save_preset', 'layout_action']);
      assert.deepEqual((await calls(p, 'layout_action')).at(-1).args, ['enable']);
    } finally { await p.close(); }
  });
  await check('cancelling the first launch saves nothing and leaves recording unavailable', async () => {
    const p = await mainPage(context, origin, firstSnapshot());
    try {
      await sheet(p).waitFor({ state: 'visible' });
      await p.locator('#wizardCancel').click(); await sheet(p).waitFor({ state: 'hidden' });
      assert.equal(await p.locator('#recordButton').isEnabled(), false);
      assert.equal((await calls(p, 'save_preset')).length, 0);
      assert.equal(await p.locator('#gameTabs [data-game]').count(), 0); assert.equal(await p.locator('#gameTabs [data-game-add]').count(), 1);
      // Removing the bundled vocabulary is a draft change only.
      await p.locator('#settingsButton').click(); await sheet(p).waitFor({ state: 'visible' });
      await p.locator('#wizardNext').click(); await p.locator('#wizardNext').click(); // 记录方法 → 准备分析 → 设备与转写
      await p.locator('#mic').selectOption('synthetic-mic');
      await p.locator('[data-remove-vocabulary="bundled-uiux-browser-fixture"]').click();
      assert.equal(await p.locator('[data-view-vocabulary="bundled-uiux-browser-fixture"]').count(), 0);
      assert.equal(await p.evaluate(() => store.draft.hotword_files.length), 0);
      await p.locator('#wizardCancel').click(); await sheet(p).waitFor({ state: 'hidden' });
      assert.equal((await calls(p, 'save_preset')).length, 0);
      await p.locator('#settingsButton').click(); await sheet(p).waitFor({ state: 'visible' });
      assert.equal(await p.locator('#sheetTitle').innerText(), '开始使用', 'the gear reopens the first setup while no game exists');
    } finally { await p.close(); }
  });
}

// ---------------------------------------------------------------- device reading during the first launch
async function deviceSetupChecks(context, origin) {
  const detected = {
    devices: {
      window: [...snapshot().devices.window, { itemName: '另一个窗口（合成测试）', itemValue: 'synthetic-other-window', itemEnabled: true }],
      monitor: [
        { itemName: '副显示器（合成测试）', itemValue: 'synthetic-secondary-display', itemEnabled: true },
        { itemName: '主显示器（合成测试，不在列表首位）', itemValue: 'synthetic-primary-display', itemEnabled: true },
      ],
      mic: [
        { itemName: '指定麦克风（合成测试）', itemValue: 'synthetic-physical-mic', itemEnabled: true },
        { itemName: '默认麦克风（合成测试）', itemValue: 'default', itemEnabled: true },
      ],
    },
    device_defaults: { monitor: 'synthetic-primary-display', mic: 'default' },
  };
  {
    const page = await mainPage(context, origin, firstSnapshot(clone(detected)));
    await sheet(page).waitFor({ state: 'visible' });
    await check('explicit device refresh changes only the draft and keeps manual choices', async () => {
      const original = await page.evaluate(() => JSON.stringify(window.__syntheticFixture.snapshot.config));
      await page.evaluate(value => { window.__syntheticFixture.refreshSnapshot = value; }, detected);
      await page.locator('#wizardNext').click(); await page.locator('#wizardNext').click(); // → 准备分析 → 设备与转写
      await page.waitForFunction(() => document.querySelector('#mic option[value="default"]'));
      await page.locator('#mic').selectOption('synthetic-physical-mic'); await page.locator('#providerLocal').click();
      await page.locator('#wizardNext').click(); // → 游戏与窗口
      await page.locator('#game').fill('合成 OBS 初始化验证');
      await page.locator('#target').selectOption('synthetic-other-window');
      const before = (await calls(page, 'refresh_device_inventory')).length;
      await page.locator('#refreshDevices').click();
      await page.waitForFunction(count => window.__syntheticFixture.calls.filter(call => call.method === 'refresh_device_inventory').length === count + 1 && !document.querySelector('#refreshDevices').disabled, before);
      assert.equal(await page.locator('#refreshDevices').innerText(), '刷新设备');
      assert.equal(await page.locator('#target').inputValue(), 'synthetic-other-window');
      assert.equal(await page.evaluate(() => store.draft.mic), 'synthetic-physical-mic');
      assert.equal(await page.evaluate(() => store.draft.source), '游戏窗口', 'a refresh never rewrites the chosen recording range');
      assert.equal(await page.locator('#deviceFeedback').innerText(), '', 'found devices need no message');
      assert.equal(await page.locator('#deviceBar').evaluate(n => n.classList.contains('quiet')), true);
      assert.equal(await page.evaluate(() => JSON.stringify(window.__syntheticFixture.snapshot.config)), original, 'setup changes only the draft');
      assert.equal((await calls(page, 'save_preset')).length, 0);
      assert.equal((await calls(page, 'refresh_devices')).length, 0, 'reading devices never restarts the recording engine');
      await screen(page, 'first-devices-refreshed-720x520');
      await page.locator('#wizardCancel').click();
      assert.equal((await calls(page, 'save_preset')).length, 0);
    });
    await page.close();
  }
  await check('first-run device step offers device reading feedback and a refresh', async () => {
    const page = await mainPage(context, origin, firstSnapshot({ devices: { window: [], monitor: [], mic: [] }, device_defaults: {} }));
    try {
      await sheet(page).waitFor({ state: 'visible' });
      await page.locator('#wizardNext').click(); await page.locator('#wizardNext').click(); // → 准备分析 → 设备与转写: the microphone must be chosen here
      assert.equal(await page.locator('#mic').isVisible(), true);
      assert.deepEqual(await page.locator('#mic option').allInnerTexts(), ['请选择麦克风']);
      const visible = { refresh: await page.locator('#refreshDevices').isVisible(), feedback: await page.locator('#deviceFeedback').isVisible() };
      await screen(page, 'first-devices-empty-720x520');
      assert.deepEqual(visible, { refresh: true, feedback: true }, 'with no microphone listed, the step that requires one shows why and how to read devices again');
    } finally { await page.close(); }
  });
  await check('first-run whole-display recording offers the display choice on the step that requires it', async () => {
    const page = await mainPage(context, origin, firstSnapshot({ device_inventory: { id: 'synthetic-first', state: 'succeeded' } }));
    try {
      await sheet(page).waitFor({ state: 'visible' });
      await page.locator('#wizardNext').click(); await page.locator('#wizardNext').click(); // → 准备分析 → 设备与转写
      await page.locator('#mic').selectOption('synthetic-mic'); await page.locator('#providerLocal').click();
      await page.locator('#source').selectOption('整个显示器');
      await page.locator('#wizardNext').click();
      const state = { step: (await stepLabels(page)).find(item => item.on).text, error: await page.locator('#wizardError').innerText(), displaySelectVisible: await page.locator('#monitor').isVisible() };
      assert.ok(state.step !== '设备与转写' || state.displaySelectVisible, `whole-display recording blocks the step without a visible display choice: ${JSON.stringify(state)}`);
    } finally { await page.close(); }
  });
}

// ---------------------------------------------------------------- window identity inside game settings
async function windowSelectionChecks(context, origin) {
  const state = snapshot();
  const saved = 'Synthetic:OldClass:game.exe', live = 'Synthetic:NewClass:game.exe';
  const other = 'Other:OtherClass:other.exe';
  state.config.window = saved;
  state.devices.window = [
    {itemName:'示例游戏（当前窗口）',itemValue:live,itemEnabled:true},
    {itemName:'另一个游戏窗口',itemValue:other,itemEnabled:true},
  ];
  state.readiness.window_selection = {requested:saved,resolved:live,status:'matched',matched_by:'exe_title'};
  const page = await mainPage(context, origin, state);
  await openSettings(page, 'game');
  await check('saved game resolves visibly to its current identity without an unavailable placeholder', async () => {
    await page.waitForFunction(value => document.querySelector('#target').value === value, live);
    assert.match(await page.locator('#target option:checked').innerText(), /已匹配当前窗口/);
    assert.doesNotMatch(await page.locator('#target').innerText(), /当前未找到/);
    assert.equal(await page.locator('#sheetMessage').innerText(), '', 'showing the current match is not an edit');
    await screen(page, 'saved-game-unique-match');
  });
  await check('polling never replaces a manually chosen different game', async () => {
    await page.locator('#target').selectOption(other);
    await page.locator('#game').click(); await page.evaluate(() => poll());
    assert.equal(await page.locator('#target').inputValue(), other);
  });
  await check('cancel preserves the original preset and reopens with the current match', async () => {
    await page.locator('#wizardCancel').click(); await openSettings(page, 'game');
    await page.waitForFunction(value => document.querySelector('#target').value === value, live);
    assert.equal(await page.evaluate(() => window.__syntheticFixture.snapshot.config.window), saved);
    assert.equal((await calls(page, 'save_preset')).length, 0);
  });
  await check('ambiguous matches retain the saved target and never select a candidate automatically', async () => {
    await patchSnapshot(page, {device_inventory:{id:'ambiguous',state:'succeeded',window_selection:{requested:saved,resolved:null,status:'ambiguous'}},readiness:{ready:false,checking:false,errors:[{code:'WINDOW_AMBIGUOUS',step:1,message:'检测到多个匹配的游戏窗口，请重新选择。'}],
      window_selection:{requested:saved,resolved:null,status:'ambiguous'}}});
    await page.locator('#game').click(); await page.evaluate(() => poll());
    assert.equal(await page.locator('#target').inputValue(), saved);
    assert.match(await page.locator('#target option:checked').innerText(), /多个匹配/);
    await page.locator('#wizardCancel').click();
    assert.equal(await page.locator('#recordButton').isDisabled(), true);
    assert.match(await page.locator('#blockers').innerText(), /多个匹配/);
  });
  await page.close();
}

// ---------------------------------------------------------------- vocabulary preview inside settings
async function vocabularyChecks(context, origin) {
  const state = snapshot();
  Object.assign(state.config, { hotword_files: [clone(bundledVocabulary)], general_hotword_files: [clone(bundledVocabulary)] });
  {
    const page = await mainPage(context, origin, state);
    await check('general vocabulary preview scrolls inside the window and returns to the draft', async () => {
      await openSettings(page, 'general');
      assert.equal(await page.locator('#hotwordFiles .chip').count(), 1);
      assert.match(await page.locator('#hotwordFiles .chip').innerText(), new RegExp(`uiux-terms\\.txt\\s*${bundledWords.length}`));
      await page.locator('#hotwordFiles [data-view-vocabulary]').click(); await page.locator('#actionDialog[open]').waitFor();
      assert.equal(await page.locator('.vocabulary-words li').count(), bundledWords.length);
      await page.locator('#actionBody').evaluate(node => node.scrollTop = node.scrollHeight);
      assert.ok(await page.locator('#actionBody').evaluate(node => node.scrollTop > 0));
      await assertInsideViewport(page, '#actionDialog'); await noHorizontalOverflow(page);
      await screen(page, 'vocabulary-preview-720x520');
      await page.keyboard.press('Escape');
      assert.equal(await page.locator('#actionDialog').evaluate(n => n.open), false);
      assert.equal(await sheet(page).isVisible(), true, 'Escape closes only the preview, not the settings');
      await page.locator('#hotwordFiles [data-remove-vocabulary]').click();
      assert.equal(await page.locator('#hotwordFiles .chip').count(), 0);
      assert.equal(await page.locator('#vocabularyCount').innerText(), '尚未选择词库');
      await closeSheet(page);
      assert.equal((await calls(page, 'save_general')).length + (await calls(page, 'save_preset')).length, 0);
    });
    await page.close();
  }
}

// ---------------------------------------------------------------- desk window (场次库 / 洞察)
// A detail action: the rare ones (打开资料文件夹, 重新整理, 导出, 原始录像, 恢复云端任务) sit in 更多.
async function deskAct(page, act) {
  if (['folder', 'process', 'export', 'raw', 'recover'].includes(act)) await page.locator('#sessionDetail [data-act="more"]').click();
  await page.locator(`#sessionDetail [data-act="${act}"]`).click();
}
const deskEnabled = page => page.locator('#sessionDetail [data-act]').evaluateAll(nodes => Object.fromEntries(nodes.map(n => [n.dataset.act, !n.disabled])));
const deskSessions = () => [
  { id: 'd1', game: '示例游戏', created: '2026-09-22T10:30:00', duration: 3725, state: '可回看', can_review: true, test: true, path: 'D:\\synthetic-only\\think-aloud-database\\d1',
    session_name: '清河探索与初次止戈', activity_details: '清河任务 + 野外探索 + 萌宠争锋', preprocessing: { state: 'complete', kinds: { obstacle: 2, confusion: 1, suggestion: 2 } } },
  { id: 'd2', game: '示例游戏', created: '2026-09-20T09:05:00', duration: 1500, state: '可回看', can_review: true, test: true, path: 'D:\\synthetic-only\\think-aloud-database\\d2', preprocessing: { state: 'none' } },
  { id: 'd3', game: '示例游戏', created: '2026-09-05T21:00:00', duration: 640, state: '转写失败', error: '合成测试：转写失败。', can_review: false, test: true, path: 'D:\\synthetic-only\\think-aloud-database\\d3' },
  { id: 'd4', game: '示例游戏', created: '2026-08-28T19:40:00', duration: 4210, state: '可回看', can_review: true, test: true, path: 'D:\\synthetic-only\\think-aloud-database\\d4',
    preprocessing: { state: 'complete', kinds: { cost: 3, confusion: 4 }, event_titles: ['萌宠争锋', '城镇养成'] } },
  { id: 'd5', game: '示例游戏', created: '2026-08-10T14:00:00', duration: 900, state: '可回看', can_review: true, test: true, path: 'D:\\synthetic-only\\think-aloud-database\\d5',
    session_name: '短场次', preprocessing: { state: 'complete', kinds: { negative: 1 } } },
];
function deskState(overrides = {}) {
  return { tab: 'sessions', game: '示例游戏 · 合成测试', sessions: deskSessions(), busy: false, recording: false,
    background_jobs: [{ session_id: 'd2', state: 'running', detail: '合成测试：后台转写中。' }], insight: { insights: 1 }, ...overrides };
}
function deskInstance(id, event, kind, at, text) {
  return { id, event_id: event, kind, said: [{ start: at, end: at + 1, text }], refers_to: { start: at, end: at + 1, basis: 'same_time' }, statement: '合成陈述：' + text, screen: '' };
}
const deskDetails = {
  d1: { id: 'd1', state: 'complete', label: '', kinds: { obstacle: 2, confusion: 1, suggestion: 2 },
    result: { coverage: null, events: [{ id: 'e1', title: '清河任务', start: 0, end: 120, summary: '合成概述：接任务后在清河找人。' }, { id: 'e2', title: '野外探索', start: 120, end: 300, summary: '' }],
      instances: [deskInstance('i1', 'e1', 'confusion', 12.5, '这个标记是什么意思我没看懂'), deskInstance('i2', 'e1', 'obstacle', 30, '找不到返回的地方只能重进'),
        deskInstance('i3', 'e1', 'obstacle', 95, '背包满了又不能直接丢东西'), deskInstance('i4', 'e2', 'suggestion', 130, '这里可以加个提示'), deskInstance('i5', 'e2', 'suggestion', 200, '地图可以标一下')] },
    activities: [{ name: '清河', event_ids: ['e1'] }],
    instance_issues: { i2: [{ id: 'TA-01', title: '目标明确仍有摩擦', role: 'support' }], i3: [{ id: 'TA-01', title: '目标明确仍有摩擦', role: 'counter' }] } },
  d2: { id: 'd2', state: 'none', label: '这一场还没有整理结果。', kinds: {}, result: null, activities: [], instance_issues: {} },
};
const deskOverview = { vault: '合成资料库', reports: [{ name: 'r.md', modified: 1, bytes: 10 }], feedback: [], tag_groups: [], tags: [], instance_tags: {}, session_labels: { d1: '0922' },
  instances: [{ session_id: 'd1', instance_id: 'i1', said_start: 30, refers_start: 28, refers_end: 31, refers_basis: 'same_time', screen: 'bag', catalog_screen: 'bag', elements: [], kind: 'obstacle', statement: '合成陈述', issue_tags: [], issue_links: [], event_id: 'e1', event_title: '清河任务' }],
  issues: [{ id: 'TA-01', title: '目标明确仍有摩擦', description: '合成议题', status: 'confirmed', support: [{ session_id: 'd1', instance_id: 'i1', reason: '合成理由' }], counter: [], children: [] }], bug_unorganized: [] };
async function deskPage(context, origin, desk = deskState(), viewport = { width: 1240, height: 900 }, layout = {}, url = '/ui/desk.html') {
  const page = await context.newPage(); await page.setViewportSize(viewport);
  await page.addInitScript(({ desk, details, overview, layout, fronts }) => {
    const f = window.__deskFixture = { desk, details, overview, layout, fronts, calls: [], reads: 0 };
    const copy = value => JSON.parse(JSON.stringify(value)), ok = data => ({ ok: true, data });
    window.pywebview = { api: new Proxy({}, { get: (_, method) => async (...args) => {
      if (method === 'desk_state') { f.reads++; return ok(copy(f.desk)); }
      if (method === 'get_overview') return ok(copy(f.overview));
      if (method === 'read_report') return ok({ name: 'r.md', text: '# 合成报告', citations: [] });
      if (method === 'thumbnail') return ok('data:image/gif;base64,R0lGODlhAQABAAAAACw=');
      if (method === 'win_set_frame_color' || method === 'ready') return ok({});
      if (method === 'get_layout') return ok(copy(f.layout));
      if (method === 'take_focus') { const focus = f.focus || null; f.focus = null; return ok(focus); }
      if (method === 'front_windows') return ok({ windows: copy(f.fronts[args[0]] || []) });
      if (method === 'follow_state') return ok(copy(f.follow || { on: false, events: 0, last: null }));
      f.calls.push({ method, args });
      if (method === 'clipboard_code') return ok(f.clipboardCode || null);
      if (method === 'set_follow') { f.follow = { on: args[0], events: f.follow?.events || 0, last: f.follow?.last || null }; return ok(copy(f.follow)); }
      if (method === 'locate') return /^TA:d\d@\d+(\.\d+)?$/.test(args[0]) ? ok({ ready: true }) : { ok: false, error: '合成测试：这不是定位码。' };
      if (method === 'save_layout') { f.layout[args[0]] = args[1]; return ok(null); }
      if (method === 'session_detail') return f.details[args[0]] ? ok(copy(f.details[args[0]])) : { ok: false, error: '合成测试：没有这一场的整理结果。' };
      if (method === 'rename_session') { f.desk.sessions.find(row => row.id === args[0]).session_name = args[1]; return ok({}); }
      if (method === 'set_game_windows') { const rows = f.fronts[args[0]] || []; rows.forEach(row => { row.game = args[1].some(item => item[0] === row.exe && item[1] === row.window_class); }); return ok({ windows: copy(rows) }); }
      if (method === 'set_acceptance') { const row = f.desk.sessions.find(item => item.id === args[0]); row.acceptance = args[1]; row.acceptance_target = args[1] ? args[2] : ''; return ok({ acceptance: args[1], acceptance_target: row.acceptance_target }); }
      if (['review_session', 'process_session', 'package_session', 'open_folder', 'open_raw', 'recover_cloud_task', 'open_review', 'show_in_insight', 'win_minimize', 'win_toggle_maximize', 'win_close'].includes(method)) return ok({});
      throw new Error('Synthetic desk harness did not authorize native action: ' + String(method));
    } }) };
  }, { desk, details: deskDetails, overview: deskOverview, layout, fronts: { d1: [
    { exe: 'Game.exe', window_class: 'GameWindow', title: '燕云十六声 [合成]', seconds: 2710, game: true },
    { exe: 'Game.exe', window_class: 'ConsoleWindowClass', title: '合成控制台', seconds: 312, game: false },
    { exe: 'popo.exe', window_class: 'Qt5QWindowIcon', title: '合成聊天窗口', seconds: 95, game: false }] } });
  await page.goto(origin + url);
  if (url === '/ui/desk.html') await page.locator('#sessionScroll .srow').first().waitFor({ state: 'attached' });
  else await page.locator('#evidenceList .card').first().waitFor({ state: 'attached' });
  return page;
}
const deskCalls = (page, method) => page.evaluate(name => window.__deskFixture.calls.filter(call => call.method === name).map(call => call.args), method);
const deskRows = page => page.locator('#sessionScroll .srow').evaluateAll(nodes => nodes.map(n => n.dataset.session));
async function deskChecks(context, origin) {
  const page = await deskPage(context, origin);
  await check('desk lists sessions by month, newest first, with sticky month headings and the game in the title bar', async () => {
    assert.equal(await page.locator('#deskGame').innerText(), '示例游戏 · 合成测试 场次库');
    assert.equal(await page.locator('.dtabs').count(), 0, 'the library is its own window, without a 洞察 tab');
    assert.deepEqual(await page.locator('#sessionScroll .month').evaluateAll(n => n.map(x => x.textContent)), ['2026 年 9 月3 场', '2026 年 8 月2 场']);
    assert.deepEqual(await deskRows(page), ['d1', 'd2', 'd3', 'd4', 'd5']);
    assert.equal(await page.locator('#sessionScroll .month').first().evaluate(n => getComputedStyle(n).position), 'sticky');
    const d4 = page.locator('#sessionScroll [data-session="d4"]');
    assert.equal(await d4.locator('.nm').innerText(), '萌宠争锋、城镇养成');
    assert.equal(await d4.locator('.nm').evaluate(n => n.classList.contains('auto')), true, 'an unnamed session shows its activities in quiet type');
    assert.deepEqual(await d4.locator('span').allInnerTexts(), ['08/28', '19:40', '萌宠争锋、城镇养成', '萌宠争锋、城镇养成', '1:10:10', '7', '']);
    assert.equal(await d4.locator('.pc b').innerText(), '7', 'problem count covers the problem kinds only');
    assert.deepEqual(await d4.locator('.fp i').evaluateAll(n => n.map(i => [i.className, i.style.flex.split(' ')[0]])), [['k-confusion', '4'], ['k-cost', '3']]);
    assert.equal(await page.locator('#sessionScroll [data-session="d1"] .pc b').innerText(), '3');
    assert.equal(await page.locator('#sessionScroll [data-session="d2"] .c-st').innerText(), '转写中', 'a session with a running job is transcribing');
    assert.equal(await page.locator('#sessionScroll [data-session="d3"] .c-st').innerText(), '转写失败');
    assert.equal(await page.locator('#sessionScroll [data-session="d2"] .pc b').count(), 0, 'unorganized sessions show no problem count');
    await noHorizontalOverflow(page);
    await screen(page, 'desk-sessions-1240x900');
  });
  await check('status segments count and filter sessions; the 问题类型 menu multi-selects', async () => {
    assert.deepEqual(await page.locator('#stateChips button').evaluateAll(n => n.map(x => x.textContent)), ['全部 5', '已整理 3', '待整理 0', '转写中 1', '失败 1']);
    await page.locator('#stateChips [data-filter="running"]').click(); assert.deepEqual(await deskRows(page), ['d2']);
    assert.equal(await page.locator('#stateChips [data-filter="running"]').getAttribute('aria-pressed'), 'true');
    await page.locator('#stateChips [data-filter="done"]').click(); assert.deepEqual(await deskRows(page), ['d1', 'd4', 'd5']);
    await page.locator('#stateChips [data-filter="failed"]').click(); assert.deepEqual(await deskRows(page), ['d3']);
    await page.locator('#stateChips [data-filter="todo"]').click(); assert.match(await page.locator('#sessionScroll').innerText(), /没有符合筛选的场次/);
    await page.locator('#stateChips [data-filter="all"]').click(); assert.deepEqual(await deskRows(page), ['d1', 'd2', 'd3', 'd4', 'd5']);
    assert.equal(await page.locator('#kindMenu').isVisible(), false);
    await page.locator('#kindToggle').click(); assert.equal(await page.locator('#kindMenu').isVisible(), true);
    await page.locator('#kindMenu [data-kind="obstacle"]').check(); assert.deepEqual(await deskRows(page), ['d1']);
    await page.locator('#kindMenu [data-kind="cost"]').check(); assert.deepEqual(await deskRows(page), ['d1', 'd4']);
    assert.equal(await page.locator('#kindMenu').isVisible(), true, 'the menu stays open while choosing');
    assert.deepEqual(await page.locator('#kindMenu input:checked').evaluateAll(n => n.map(b => b.dataset.kind)), ['obstacle', 'cost']);
    assert.equal(await page.locator('#kindToggle').innerText(), '问题类型 · 2');
    assert.deepEqual(await page.locator('#sessionScroll .pc').allInnerTexts(), ['2/3', '3/7'], 'rows count only the picked kinds, out of all problems');
    assert.deepEqual(await page.locator('#sessionScroll [data-session="d4"] .fp i').evaluateAll(n => n.map(i => [i.className, getComputedStyle(i).opacity])), [['k-confusion dim', '0.25'], ['k-cost', '1']]);
    const chips = () => page.locator('#sessionDetail .fd-chip').evaluateAll(n => n.map(b => [b.dataset.filter, b.disabled, b.getAttribute('aria-pressed')]));
    assert.deepEqual(await chips(), [['confusion', true, 'false'], ['obstacle', true, 'true'], ['cost', true, 'true'], ['other', true, 'false']], 'the detail follows the desk filter and cannot change it');
    await screen(page, 'desk-kind-menu-1240x900');
    await page.locator('#sessionScroll').click({ position: { x: 4, y: 4 } }); assert.equal(await page.locator('#kindMenu').isVisible(), false, 'a click elsewhere closes it');
    await page.locator('#stateChips [data-filter="running"]').click(); assert.match(await page.locator('#sessionScroll').innerText(), /没有符合筛选的场次/);
    await page.locator('#stateChips [data-filter="all"]').click();
    await page.locator('#kindToggle').click(); await page.locator('#kindMenu [data-kind="obstacle"]').uncheck(); await page.locator('#kindMenu [data-kind="cost"]').uncheck();
    assert.equal(await page.locator('#kindToggle').innerText(), '问题类型');
    assert.deepEqual(await deskRows(page), ['d1', 'd2', 'd3', 'd4', 'd5']);
    assert.deepEqual((await chips()).map(([, disabled, pressed]) => [disabled, pressed]), [[false, 'false'], [false, 'false'], [false, 'false']], 'without a desk filter the detail filters on its own again');
    await page.locator('#kindToggle').click();
  });
  await check('sorting by problems drops month headings; keyboard selection works; search filters names and activities', async () => {
    await page.locator('#sortSelect').focus(); await page.keyboard.press('ArrowDown');
    assert.equal(await page.locator('#sortSelect').inputValue(), 'problems');
    assert.deepEqual((await deskRows(page)).slice(0, 3), ['d4', 'd1', 'd5']);
    assert.equal(await page.locator('#sessionScroll .month').count(), 0);
    await page.locator('#sortSelect').selectOption('time'); assert.equal(await page.locator('#sessionScroll .month').count(), 2);
    assert.equal(await page.locator('#searchInput').isVisible(), true);
    await page.locator('#searchInput').fill('萌宠'); assert.deepEqual(await deskRows(page), ['d1', 'd4']);
    await page.locator('#searchInput').fill(''); assert.deepEqual(await deskRows(page), ['d1', 'd2', 'd3', 'd4', 'd5'], 'clearing the search shows everything');
  });
  await check('the first session opens by default; its detail shows the same 问题 and 体验事件 views as review', async () => {
    await page.locator('#sessionDetail .fd-group').first().waitFor();
    assert.deepEqual(await deskCalls(page, 'session_detail'), [['d1']]);
    assert.equal(await page.locator('#sessionScroll [data-session="d1"]').evaluate(n => n.classList.contains('sel')), true);
    assert.equal(await page.locator('#sessionDetail h1').innerText(), '清河探索与初次止戈');
    assert.equal(await page.locator('#sessionDetail .d-meta').innerText(), '9月22日 周二 · 10:30–11:32 · 1:02:05');
    assert.deepEqual(await page.locator('#sessionDetail [data-dview]').allInnerTexts(), ['问题 3', '体验事件 2']);
    assert.deepEqual(await page.locator('#sessionDetail [data-dview].on').evaluate(n => { const s = getComputedStyle(n); return [s.boxShadow, s.borderRadius, s.fontWeight]; }),
      ['rgb(34, 30, 25) 0px -2px 0px 0px inset', '0px', '700'], 'detail tabs use a square ink underline');
    const x = sel => page.locator('#sessionScroll [data-session="d1"] ' + sel).evaluate(n => n.getBoundingClientRect().left);
    assert.ok(await x('.day') < await x('.c-start') && await x('.c-start') < await x('.nm'), 'start time sits between the date and the title');
    assert.deepEqual(await page.locator('#sessionDetail .fd-view>.fd-group .fd-gh').evaluateAll(n => n.map(x => x.querySelector('.fd-name').textContent + x.querySelector('small').textContent)), ['困惑1', '阻碍2', '其他2']);
    assert.equal(await page.locator('#sessionDetail .d-sum').count(), 0, 'the tabs and kind chips carry the distribution once');
    assert.deepEqual(await page.locator('#sessionDetail .fd-chip').evaluateAll(n => n.map(x => x.dataset.filter)), ['confusion', 'obstacle', 'other'], 'kinds with nothing to show have no chip');
    assert.equal(await page.locator('[data-act="handoff"]').count(), 0, 'organized sessions need no hand-off');
    await page.locator('#sessionDetail .fd-at[data-seek="30"]').click();
    assert.deepEqual((await deskCalls(page, 'open_review')).at(-1), ['d1', 30, 'problems', ''], 'a problem opens review on 问题 at the moment it was said');
    await screen(page, 'desk-detail-1240x900');
    await page.locator('#sessionDetail [data-dview="events"]').click();
    assert.equal(await page.locator('#sessionDetail .fd-sec').count(), 2);
    assert.deepEqual(await page.locator('#sessionDetail [data-sec="e1"] .fd-tag').allInnerTexts(), ['清河']);
    await page.locator('#sessionDetail [data-section-time][data-seek="120"]').click();
    assert.deepEqual((await deskCalls(page, 'open_review')).at(-1), ['d1', 120, 'events', 'e2'], 'an event opens review on 体验事件 with that event');
    assert.equal(await page.locator('#sessionDetail .unnamed').count(), 0);
    await screen(page, 'desk-detail-events-1240x900');
    await page.locator('#sessionDetail [data-dview="problems"]').click();
  });
  await check('a problem type folds from its header; the header keeps the strip and fill of its kind', async () => {
    const group = page.locator('#sessionDetail .fd-view>.fd-group.k-obstacle'), head = group.locator('[data-fold]');
    const sheet = await page.locator('#sessionDetail').evaluate(n => getComputedStyle(n).backgroundColor);
    assert.equal(await head.evaluate(n => getComputedStyle(n).borderLeftWidth), '3px', 'a strong strip on the left of the header');
    assert.notEqual(await head.evaluate(n => getComputedStyle(n).backgroundColor), sheet, 'the header has a weak fill of the same hue');
    const before = await head.boundingBox();await head.hover();assert.deepEqual(await head.boundingBox(), before, 'hover never resizes the header');
    await head.click(); assert.equal(await head.getAttribute('aria-expanded'), 'false'); assert.equal(await group.locator('.fd-rows').isHidden(), true);
    assert.ok(Math.abs((await head.boundingBox()).y - before.y) <= 1, 'the clicked header stays where it was');
    await head.click(); assert.equal(await group.locator('.fd-row').count(), 2);
  });
  await check('detail actions call the matching bridge methods; rename, process and recover confirm first', async () => {
    assert.equal(await page.locator('#moreMenu').isVisible(), false);
    await page.locator('#sessionDetail [data-act="copy"]').click();
    assert.equal(await page.evaluate(() => navigator.clipboard.readText()), 'D:\\synthetic-only\\think-aloud-database\\d1');
    assert.equal(await page.locator('#copyPath').innerText(), '已复制');
    for (const [act, method] of [['review', 'review_session'], ['folder', 'open_folder'], ['raw', 'open_raw'], ['export', 'package_session']]) {
      await deskAct(page, act);
      assert.equal(await page.locator('#moreMenu').isVisible(), false, `${act}: 更多 closes after a choice`);
      await page.waitForFunction(name => window.__deskFixture.calls.some(call => call.method === name), method);
      assert.deepEqual((await deskCalls(page, method)).at(-1), ['d1'], act);
    }
    await deskAct(page, 'process'); await page.locator('#deskDialog[open]').waitFor();
    assert.match(await page.locator('#deskDialogBody').innerText(), /会上传这一场的麦克风录音/);
    assert.equal((await deskCalls(page, 'process_session')).length, 0, 'nothing starts before confirmation');
    await page.locator('#deskDialogFoot .btn.solid').click(); await page.waitForFunction(() => !document.querySelector('#deskDialog').open);
    assert.deepEqual(await deskCalls(page, 'process_session'), [['d1']]);
    // Rename in place: the pencil turns the title into a field; Esc keeps the name, Enter saves it.
    await page.locator('#detailTitle [data-act="rename"]').click();
    assert.equal(await page.locator('#renameInput').inputValue(), '清河探索与初次止戈');
    assert.equal(await page.evaluate(() => document.activeElement.id), 'renameInput');
    await page.keyboard.press('Escape'); assert.equal(await page.locator('#renameInput').count(), 0);
    assert.equal((await deskCalls(page, 'rename_session')).length, 0);
    await page.locator('#detailTitle [data-act="rename"]').click(); await page.locator('#renameInput').fill('合成新名称'); await page.keyboard.press('Enter');
    await page.waitForFunction(() => window.__deskFixture.calls.some(call => call.method === 'rename_session'));
    assert.deepEqual(await deskCalls(page, 'rename_session'), [['d1', '合成新名称']]);
    await page.waitForFunction(() => document.querySelector('#detailTitle .tt')?.textContent === '合成新名称');
    await page.waitForFunction(() => document.querySelector('#sessionScroll [data-session="d1"] .nm').textContent.includes('合成新名称'));
    await deskAct(page, 'recover'); await page.locator('#deskDialog[open]').waitFor();
    await page.locator('#deskDialogFoot .btn.solid').click();
    assert.equal(await page.locator('#deskDialog').evaluate(n => n.open), true, 'an empty task id keeps the dialog open');
    assert.equal((await deskCalls(page, 'recover_cloud_task')).length, 0);
    await page.locator('#recoverInput').fill('synthetic-task-123'); await page.locator('#deskDialogFoot .btn.solid').click();
    await page.waitForFunction(() => !document.querySelector('#deskDialog').open);
    assert.deepEqual(await deskCalls(page, 'recover_cloud_task'), [['d1', 'synthetic-task-123']]);
  });
  await check('an unorganized session offers the hand-off; while it is processing, only safe actions stay enabled', async () => {
    await page.locator('#sessionScroll [data-session="d2"]').click(); await page.locator('#sessionDetail [data-act="handoff"]').waitFor();
    assert.deepEqual((await deskCalls(page, 'session_detail')).at(-1), ['d2']);
    assert.equal(await page.locator('#sessionDetail h1').innerText(), '09:05 开始的记录', 'no 未命名 prefix');
    assert.match(await page.locator('#sessionDetail').innerText(), /合成测试：后台转写中。/);
    assert.deepEqual(await deskEnabled(page), { review: true, handoff: true, direct: true, rename: true, copy: true, more: true, folder: true, process: false, export: false, raw: true, recover: false });
    await page.locator('[data-act="handoff"]').click(); await page.waitForFunction(() => document.querySelector('#deskToast').classList.contains('show'));
    const copied = await page.evaluate(() => navigator.clipboard.readText());
    assert.match(copied, /场次文件夹：D:\\synthetic-only\\think-aloud-database\\d2/); assert.match(copied, /只整理这一场/);
    await screen(page, 'desk-transcribing-1240x900');
  });
  await check('跑测直出 from the desk copies the session straight away; no direct copy for a failed session', async () => {
    // Trigger path 1: the designer copies the one-stop instruction for a session still transcribing.
    await page.evaluate(() => navigator.clipboard.writeText(''));
    await page.locator('#sessionDetail [data-act="direct"]').click();
    await page.waitForFunction(async () => (await navigator.clipboard.readText()).length > 0);
    assert.equal(await page.locator('#deskDialog').evaluate(n => n.open), false, 'no dialog stands between the click and the copy');
    const copied = await page.evaluate(() => navigator.clipboard.readText());
    // The fixture's session folders sit directly in the library (no 场次 level), so 资料库 is only checked to be there.
    assert.match(copied, /场次编号：d2\r?\n场次文件夹：D:\\synthetic-only\\think-aloud-database\\d2\r?\n资料库：[^\r\n]+\r?\n/);
    assert.doesNotMatch(copied, /公共表链接/);
    assert.match(copied, /transcription-status "D:\\synthetic-only\\think-aloud-database\\d2"/);
  });
  await check('定位: Ctrl+G opens the box prefilled from the clipboard; Enter opens review; 跟随剪贴板 shows when on', async () => {
    // Trigger path 1: the designer checks a row of the draft sheet and pastes its 核对 code into the app.
    await page.evaluate(() => { window.__deskFixture.clipboardCode = 'TA:d1@95.5'; });
    await page.locator('#sessionScroll').click({ position: { x: 4, y: 4 } });
    await page.keyboard.press('Control+g');
    await page.locator('#locateMenu').waitFor();
    await page.waitForFunction(() => document.querySelector('#locateInput').value === 'TA:d1@95.5');
    assert.equal(await page.evaluate(() => document.activeElement.id), 'locateInput');
    await screen(page, 'desk-locate-1240x900');
    await page.keyboard.press('Enter');
    await page.waitForFunction(() => document.querySelector('#locateMenu').classList.contains('hidden'));
    assert.deepEqual((await deskCalls(page, 'locate')).at(-1), ['TA:d1@95.5']);
    await page.locator('#locateToggle').click(); await page.locator('#locateInput').fill('不是定位码'); await page.keyboard.press('Enter');
    await page.waitForFunction(() => document.querySelector('#deskToast').textContent.includes('这不是定位码'));
    assert.equal(await page.locator('#locateMenu').isVisible(), true, 'a bad code keeps the box open');
    assert.equal(await page.locator('#locateToggle').innerText(), '定位');
    await page.locator('#followClipboard').check();
    await page.waitForFunction(() => document.querySelector('#locateToggle').textContent === '定位 · 跟随剪贴板');
    assert.deepEqual((await deskCalls(page, 'set_follow')).at(-1), [true]);
    assert.equal(await page.locator('#locateToggle').evaluate(n => n.classList.contains('on')), true);
    await screen(page, 'desk-follow-on-1240x900');
    await page.locator('#followClipboard').uncheck();
    await page.waitForFunction(() => document.querySelector('#locateToggle').textContent === '定位');
    await page.keyboard.press('Escape'); await page.locator('#sessionScroll').click({ position: { x: 4, y: 4 } });
    assert.equal(await page.locator('#locateMenu').isVisible(), false);
  });
  await check('a failed session without a playable recording cannot be reviewed; its other actions stay available', async () => {
    await page.locator('#sessionScroll [data-session="d3"]').click(); await page.waitForFunction(() => document.querySelector('#sessionDetail h1')?.textContent.includes('21:00'));
    assert.match(await page.locator('#sessionDetail').innerText(), /合成测试：转写失败。/);
    assert.deepEqual(await deskEnabled(page), { review: false, handoff: true, rename: true, copy: true, more: true, folder: true, process: true, export: true, raw: true, recover: true });
    await screen(page, 'desk-failed-1240x900');
  });
  await check('while recording, processing, export and cloud recovery lock on every session', async () => {
    await page.locator('#sessionScroll [data-session="d1"]').click(); await page.locator('#sessionDetail .fd-group').first().waitFor();
    await page.evaluate(() => { window.__deskFixture.desk.busy = true; window.__deskFixture.desk.recording = true; });
    await page.waitForFunction(() => document.querySelector('#sessionDetail [data-act="process"]')?.disabled === true, null, { timeout: 8000 });
    assert.deepEqual(await deskEnabled(page), { review: true, rename: true, 'copy-export': true, copy: true, more: true, folder: true, process: false, export: false, raw: true, recover: false });
    await page.evaluate(() => { window.__deskFixture.desk.busy = false; window.__deskFixture.desk.recording = false; });
    await page.waitForFunction(() => document.querySelector('#sessionDetail [data-act="process"]')?.disabled === false, null, { timeout: 8000 });
  });
  await check('a judgment cited by an insight carries its 洞察 link; a click opens the insight window on it', async () => {
    assert.equal(await page.locator('#sessionDetail .grp').count(), 0, 'no 关联洞察 section: the library does not depend on insight');
    assert.deepEqual(await page.locator('#sessionDetail .fd-insight-link').allInnerTexts(), ['洞察：目标明确仍有摩擦', '反例 · 洞察：目标明确仍有摩擦']);
    const reviews = (await deskCalls(page, 'open_review')).length;
    await page.locator('#sessionDetail [data-item="i2"] .fd-insight-link').click();
    assert.deepEqual((await deskCalls(page, 'show_in_insight')).at(-1), ['d1', 'i2', 'TA-01']);
    assert.equal((await deskCalls(page, 'open_review')).length, reviews, 'the link does not also open review');
  });
  await check('the game window of a whole-screen session is picked again from the windows that were in front', async () => {
    // 触发路径：录的是整个屏幕、录前选错了游戏窗口；录完在场次库详情展开「游戏窗口」，改勾另一个窗口。
    const fronts = page.locator('#sessionDetail .d-fronts');
    await fronts.waitFor();
    assert.equal((await fronts.locator('summary').innerText()).trim(), '游戏窗口：Game.exe');
    assert.equal(await fronts.locator('label').first().isVisible(), false, 'folded until asked for');
    await fronts.locator('summary').click();
    assert.deepEqual(await fronts.locator('label .t').allInnerTexts(), ['在前台 45:10', '在前台 05:12', '在前台 01:35']);
    await fronts.locator('input').nth(1).check();
    await page.waitForFunction(() => window.__deskFixture.calls.some(call => call.method === 'set_game_windows'));
    assert.deepEqual((await deskCalls(page, 'set_game_windows')).at(-1), ['d1', [['Game.exe', 'GameWindow'], ['Game.exe', 'ConsoleWindowClass']]]);
    await page.waitForFunction(() => document.querySelectorAll('#sessionDetail .d-fronts input:checked').length === 2);
    assert.equal(await page.locator('#sessionDetail .d-fronts').getAttribute('open') !== null, true, 'stays open after saving');
    await screen(page, 'desk-game-windows-1240x900');
    await page.locator('#sessionDetail .d-fronts input').nth(1).uncheck();
    await page.waitForFunction(() => document.querySelectorAll('#sessionDetail .d-fronts input:checked').length === 1);
    await page.locator('#sessionDetail .d-fronts summary').click();
  });
  await check('a session is marked as version acceptance with an optional target; the list marks it', async () => {
    // 触发路径：用户在场次库详情打开「版本验收」，填验收对象「新手引导」，回车保存；列表标题后出现「验收」。
    assert.equal(await page.locator('#acceptTarget').count(), 0, 'no target field until it is switched on');
    await page.locator('#sessionDetail [data-accept]').check();
    await page.locator('#acceptTarget').waitFor();
    assert.deepEqual((await deskCalls(page, 'set_acceptance')).at(-1), ['d1', true, '']);
    await page.locator('#acceptTarget').fill('新手引导'); await page.keyboard.press('Enter');
    await page.waitForFunction(() => window.__deskFixture.calls.filter(call => call.method === 'set_acceptance').length === 2);
    assert.deepEqual((await deskCalls(page, 'set_acceptance')).at(-1), ['d1', true, '新手引导']);
    await page.locator('#sessionScroll [data-session="d1"] .acc').waitFor();
    assert.equal(await page.locator('#acceptTarget').inputValue(), '新手引导');
    await screen(page, 'desk-acceptance-1240x900');
    await page.locator('#sessionDetail [data-accept]').uncheck();
    await page.waitForFunction(() => !document.querySelector('#sessionScroll [data-session="d1"] .acc'));
    assert.deepEqual((await deskCalls(page, 'set_acceptance')).at(-1), ['d1', false, '新手引导'], 'the target is kept for switching back');
    await page.locator('#sessionDetail [data-act="copy-export"]').click();
    await page.waitForFunction(() => document.querySelector('#deskToast').textContent.includes('导出指令已复制'));
    const copied = await page.evaluate(() => navigator.clipboard.readText());
    assert.match(copied, /think-aloud-export/); assert.match(copied, /公共表链接：/); assert.match(copied, /场次编号：d1/);
  });
  await check('the column split drags between pixel minimums, follows the arrow keys and is saved', async () => {
    const handle = page.locator('#deskSplit'), widths = () => page.evaluate(() => [document.querySelector('.list').offsetWidth, document.querySelector('#sessionDetail').offsetWidth]);
    assert.equal(await handle.getAttribute('role'), 'separator');
    const at = await handle.boundingBox(), y = at.y + at.height / 2;
    await page.mouse.move(at.x + at.width / 2, y); await page.mouse.down(); await page.mouse.move(10, y, { steps: 4 }); await page.mouse.up();
    assert.equal((await widths())[0], 620, 'the list stops at 620 px');
    const left = await handle.boundingBox();
    await page.mouse.move(left.x + left.width / 2, y); await page.mouse.down(); await page.mouse.move(1230, y, { steps: 4 }); await page.mouse.up();
    assert.equal((await widths())[1], 360, 'the detail stops at 360 px');
    await screen(page, 'desk-split-narrow-detail-1240x900');
    await handle.focus(); await page.keyboard.press('Home'); assert.equal((await widths())[0], 620);
    await page.keyboard.press('ArrowRight'); assert.ok((await widths())[0] > 620, 'an arrow key widens the list');
    const saved = await deskCalls(page, 'save_layout');
    assert.ok(saved.length >= 3 && saved.every(([key, ratio]) => key === 'sessions' && ratio > 0 && ratio < 1), JSON.stringify(saved));
    await page.keyboard.press('Enter');
  });
  await check('desk window buttons hand off to the native frame', async () => {
    for (const name of ['min', 'max', 'close']) await page.locator(`.tb [data-win="${name}"]`).click();
    assert.deepEqual((await page.evaluate(() => window.__deskFixture.calls.map(call => call.method))).filter(name => name.startsWith('win_')), ['win_minimize', 'win_toggle_maximize', 'win_close']);
  });
  await page.close();
  await check('a session whose result is still being checked reads 核对中 and counts as neither organized nor waiting', async () => {
    // 触发路径：用户 → 打开场次库 → 场次列表先返回、结果在后台核对（state=checking）→ 状态列“核对中” → 不修会被算进“待整理”。
    const sessions = deskSessions().map(row => row.id === 'd1' ? { ...row, preprocessing: { state: 'checking', label: '核对中' } } : row);
    const p = await deskPage(context, origin, deskState({ sessions }));
    try {
      assert.equal(await p.locator('#sessionScroll [data-session="d1"] .c-st').innerText(), '核对中');
      assert.equal(await p.locator('#sessionScroll [data-session="d1"] .pc b').count(), 0, 'no problem count before the result is validated');
      assert.deepEqual(await p.locator('#stateChips button').evaluateAll(n => n.map(x => x.textContent)), ['全部 5', '已整理 2', '待整理 0', '转写中 1', '失败 1']);
    } finally { await p.close(); }
  });
  await check('a saved split is applied on open; both windows fit their minimum sizes', async () => {
    const p = await deskPage(context, origin, deskState(), { width: 1040, height: 600 }, { sessions: 0.9 });
    try {
      await p.locator('#sessionDetail .fd-group').first().waitFor();
      await p.waitForFunction(() => document.querySelector('#sessionDetail').offsetWidth === 360);
      await noHorizontalOverflow(p);
      for (const selector of ['#sessionScroll', '#sessionDetail', '.tb [data-win="close"]', '#kindToggle', '#sortSelect']) await assertInsideViewport(p, selector);
      assert.equal(await p.locator('#sessionScroll [data-session="d1"] .c-start').isVisible(), true, 'the start column stays at the minimum width');
      assert.ok((await box(p, '#sessionScroll [data-session="d1"] .nm')).width >= 120, 'session names keep room at the minimum size');
      await screen(p, 'desk-sessions-1040x600');
    } finally { await p.close(); }
    const q = await deskPage(context, origin, deskState(), { width: 900, height: 600 }, { insight: 0.3 }, '/ui/desk-insight.html');
    try {
      await q.waitForFunction(() => document.querySelector('#deskGame').textContent.endsWith('洞察') && document.querySelector('.left-col').offsetWidth === 440);
      assert.equal(await q.locator('#deskGame').innerText(), '示例游戏 · 合成测试 洞察');
      assert.ok(await q.locator('.right-col').evaluate(n => n.offsetWidth) >= 400);
      await noHorizontalOverflow(q); await screen(q, 'desk-insight-900x600');
      await q.setViewportSize({ width: 1240, height: 900 }); await q.locator('#insightSplit').focus(); await q.keyboard.press('End');
      assert.equal(await q.locator('.right-col').evaluate(n => n.offsetWidth), 400, 'the evidence column keeps 400 px');
      assert.equal((await deskCalls(q, 'save_layout')).at(-1)[0], 'insight');
      await q.evaluate(() => { window.__deskFixture.focus = ['d1', 'i1', 'TA-01']; return window.insightBridge.pull(); });
      assert.equal(await q.locator('#evidenceList .card[data-key]').first().evaluate(n => n.classList.contains('flash')), true, 'a 洞察 link selects that evidence');
      await screen(q, 'desk-insight-1240x900');
    } finally { await q.close(); }
  });
}

async function reviewChecks(context, origin) {
  const page = await context.newPage(); await page.setViewportSize({ width: 1240, height: 900 }); await bridge(page);
  await page.goto(origin + '/review'); await page.locator('#lines .line').first().waitFor();
  try { await page.waitForFunction(() => document.querySelector('#video').readyState >= 1); }
  catch (error) {
    const diagnostic = await page.locator('#video').evaluate(node => ({ readyState: node.readyState, networkState: node.networkState, currentSrc: node.currentSrc, src: node.getAttribute('src'), error: node.error && { code: node.error.code, message: node.error.message }, vp8: node.canPlayType('video/webm;codecs=vp8'), status: document.querySelector('#status').textContent }));
    evidence.reviewMediaDiagnostic = { ...diagnostic, fixtureBytes: media?.length, fixtureHeader: media?.subarray(0, 24).toString('hex') };
    await screen(page, 'review-media-failure');
    throw new Error(`${error.message}\nSynthetic media diagnostic: ${JSON.stringify(evidence.reviewMediaDiagnostic)}`);
  }
  // Media metadata is ready before the next rendered source-fit pass. Measure
  // the settled layout, then prove user scrolling cannot change that geometry.
  await page.evaluate(async()=>{for(let i=0;i<6;i++)await new Promise(requestAnimationFrame);});
  await check('synthetic video genuinely loads and review reports readiness', async () => {
    const readiness = await calls(page, 'ready'); assert.ok(readiness.some(call => call.args[0] === null));
    assert.equal(await page.locator('#testLabel').isVisible(), true);
    assert.equal(await page.locator('#status').innerText(), '');
    return { video: 'Browser-generated test pattern (not a captured game)', ready: readiness };
  });
  await check('transcript scroll preserves video geometry and pauses follow', async () => {
    await unchangedBounds(page, '#videoPane', async () => {
      await page.locator('#lines').hover(); await page.mouse.wheel(0, 550);
      await page.waitForFunction(() => document.querySelector('#lines').scrollTop > 0);
    });
    assert.equal(await page.locator('#follow').innerText(), '恢复跟随');
    assert.equal(await page.locator('#follow').getAttribute('aria-pressed'), 'false');
    await page.locator('#follow').click(); assert.equal(await page.locator('#follow').getAttribute('aria-pressed'), 'true');
  });
  await check('a 定位 code for the open session moves this review to its moment and resumes follow', async () => {
    await page.locator('#lines').hover(); await page.mouse.wheel(0, 300);
    await page.waitForFunction(() => document.querySelector('#follow').getAttribute('aria-pressed') === 'false');
    await page.evaluate(() => window.reviewSeek(2.5));
    await page.waitForFunction(() => Math.abs(document.querySelector('video').currentTime - 2.5) < 0.6);
    await page.evaluate(() => { window.reviewPlayer.pause(); });
    assert.equal(await page.locator('#follow').getAttribute('aria-pressed'), 'true');
    return { time: await page.evaluate(() => document.querySelector('video').currentTime) };
  });
  await check('playing a quote marks its original words with a timestamp divider', async () => {
    await page.locator('#lines').evaluate(node => { node.scrollTop = 0; });
    await page.locator('#lines .line').first().click();
    await page.waitForFunction(() => document.querySelector('#lines .line.active'));
    await page.evaluate(() => { window.reviewPlayer.pause(); });
    const selected = page.locator('#lines .line.active').first();
    assert.equal(await selected.getAttribute('aria-current'), 'true');
    const detail = await selected.evaluate(node => {
      const time = node.querySelector('time'), text = node.querySelector('.segment-text');
      const css = getComputedStyle(time), next = getComputedStyle(text), row = getComputedStyle(node);
      return { time: { ...time.getBoundingClientRect().toJSON() }, text: { ...text.getBoundingClientRect().toJSON() }, divider: css.borderRightWidth, textDivider: next.borderLeftWidth, dividerColor: next.borderLeftColor, rowBorder: row.borderLeftWidth };
    });
    assert.ok(parseFloat(detail.divider) > 0 || parseFloat(detail.textDivider) > 0, 'selected row needs a separator between timestamp and original words');
    assert.notEqual(detail.dividerColor, 'rgba(0, 0, 0, 0)', 'selected separator is visible');
    assert.ok(detail.text.x > detail.time.x, 'timestamp precedes quote in the wide layout');
    await screen(page, 'review-light-1240x900');
    return detail;
  });
  await check('review search filters original words; split copy keeps its geometry and keyboard behavior', async () => {
    await page.locator('#search').fill('返回'); assert.equal(await page.locator('#lines .line:visible').count(), 12);
    await page.locator('#search').press('ArrowLeft'); assert.equal(await page.locator('#search').inputValue(), '返回');
    await page.locator('#search').fill('');
    await unchangedBounds(page, '#copySplit', async () => { await page.locator('#copyPath').click(); await page.waitForFunction(() => document.querySelector('#copyLabel').textContent === 'copied!'); });
    assert.equal((await calls(page, 'copy_path')).at(-1).args[0], 'vault');
    await page.locator('#fileActionsToggle').focus(); await page.keyboard.press('ArrowDown');
    assert.equal(await page.locator('#fileActionsToggle').getAttribute('aria-expanded'), 'true');
    await assertInsideViewport(page, '#fileActions');
    await page.locator('#fileActions [data-copy="transcript"]').click();
    assert.equal((await calls(page, 'copy_path')).at(-1).args[0], 'transcript');
    await page.locator('#fileActionsToggle').click(); await page.keyboard.press('Escape');
    assert.equal(await page.locator('#fileActionsToggle').getAttribute('aria-expanded'), 'false');
  });
  await check('review divider works by keyboard without scrolling the document', async () => {
    const initial = Number(await page.locator('#reviewSplitter').getAttribute('aria-valuenow'));
    await page.locator('#reviewSplitter').focus(); await page.keyboard.press('ArrowLeft');
    const after = Number(await page.locator('#reviewSplitter').getAttribute('aria-valuenow'));
    assert.ok(after < initial); assert.ok((await calls(page, 'save_layout')).length > 0);
    await page.keyboard.press('Enter'); await noHorizontalOverflow(page);
    assert.equal(await page.evaluate(() => document.scrollingElement.scrollTop), 0);
    await screen(page, 'review-1240x900');
  });
  await check('compact stacked review keeps video fixed, transcript scrollable and copy menu in bounds', async () => {
    await page.setViewportSize({ width: 560, height: 540 });
    await page.waitForFunction(() => document.querySelector('#reviewSplitter').getAttribute('aria-orientation') === 'horizontal');
    await unchangedBounds(page, '#videoPane', async () => {
      await page.locator('#lines').hover(); await page.mouse.wheel(0, 450);
      await page.waitForFunction(() => document.querySelector('#lines').scrollTop > 0);
    });
    const pane = await box(page, '#videoPane'), transcript = await box(page, '#transcriptPane');
    assert.ok(transcript.y >= pane.y + pane.height, 'compact panes stack');
    assert.ok((await box(page, '#lines')).height >= 32, 'transcript retains usable space');
    await noHorizontalOverflow(page); await assertInsideViewport(page, '#copySplit');
    await page.locator('#lines').evaluate(node => { node.scrollTop = 0; });
    await screen(page, 'review-560x540');
    await page.locator('#fileActionsToggle').click(); await assertInsideViewport(page, '#fileActions');
    await screen(page, 'review-copy-menu-560x540'); await page.keyboard.press('Escape');
  });
  await check('compact review makes the mic interval directly clickable and multiple intervals selectable', async () => {
    // 触发路径：用户 → 小窗口回看 → 从时段跳到无声前 → 不应让定位入口挤在打不开的滚动区。
    for (const gaps of [1, 3]) {
      await page.goto(origin + '/review?gaps=' + gaps);
      await page.waitForFunction(() => document.querySelector('#video').readyState >= 2);
      await assertInsideViewport(page, '#voiceSeek');
      assert.equal(await page.locator('#voiceTimes').isVisible(), gaps > 1);
      const rect = await box(page, '#voiceSeek');
      assert.ok(rect.height >= 24);
      assert.ok(await page.locator('#voiceNotice').evaluate(el=>el.parentElement.classList.contains('transcript-heading')));
      if (gaps === 1) {
        assert.match(await page.locator('#voiceSeek').innerText(), /约 00:02/);
        await page.locator('#voiceSeek').click({ timeout: 2500 });
        await page.waitForFunction(() => document.querySelector('#video').currentTime >= .95);
      } else {
        assert.equal(await page.locator('#voiceTimes option').count(), 3);
        await page.locator('#voiceTimes').selectOption({ index: 1 });
        assert.equal(await page.locator('#voiceTimes').evaluate(n=>n.selectedIndex), 1);
      }
      await noHorizontalOverflow(page);
      await screen(page, 'review-mic-' + gaps + '-560x540');
    }
  });
  await page.close();
}

async function main() {
  fs.mkdirSync(output, { recursive: true });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const origin = `http://127.0.0.1:${server.address().port}`;
  const browser = await chromium.launch({ headless: true, channel: process.env.TAR_UI_CHANNEL || 'msedge' });
  try {
    if(!process.env.TAR_UI_ONLY||process.env.TAR_UI_ONLY==='review')await makeSyntheticVideo(browser, origin);
    const context = await browser.newContext({ viewport: MAIN, deviceScaleFactor: 1 });
    await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin });
    context.setDefaultTimeout(6000); context.setDefaultNavigationTimeout(10000);
    await context.route('**/*', route => {
      if (route.request().url().startsWith(origin + '/')) return route.continue();
      evidence.errors.push(`Blocked non-fixture request: ${route.request().url()}`); return route.abort();
    });
    context.on('page', page => page.on('pageerror', error => evidence.errors.push(error.message)));
    for (const [name, task] of [['recorder scenarios', homeChecks], ['settings scenarios', settingsChecks], ['new game scenarios', newGameChecks], ['first launch scenario', firstUseChecks], ['device setup scenarios', deviceSetupChecks], ['window scenarios', windowSelectionChecks], ['vocabulary scenarios', vocabularyChecks], ['update scenarios', updateChecks], ['desk scenarios', deskChecks], ['review scenarios', reviewChecks]]) {
      if(process.env.TAR_UI_ONLY&&!name.startsWith(process.env.TAR_UI_ONLY+' '))continue;
      (evidence.scenarios||=[]).push(name);
      await check(name, () => task(context, origin));
    }
    await check('no browser exceptions or unexpected network requests', () => assert.deepEqual(evidence.errors, []));
    await context.close();
  } finally { await browser.close(); server.close(); }
  evidence.passed = evidence.checks.every(result => result.pass);
  fs.writeFileSync(path.join(output, 'acceptance.json'), JSON.stringify(evidence, null, 2));
  console.log(JSON.stringify({ passed: evidence.passed, checks: evidence.checks.length, failures: evidence.checks.filter(result => !result.pass), screenshots: evidence.screenshots.length, output }, null, 2));
  if (!evidence.passed) process.exitCode = 1;
}
main().catch(error => { console.error(error.stack); server.close(); process.exitCode = 1; });

// ---------------------------------------------------------------- version and updates (设置 → 通用 → 版本与更新)
async function updateChecks(context,origin){
  const page=await mainPage(context,origin);await page.waitForFunction(()=>!document.querySelector('#recordButton').disabled);
  const base={current_version:'0.6.0-preview.3',state:'idle',latest_version:null,include_prerelease:false,can_install:false,install_blockers:[],review_count:0};
  const updates=async value=>{await patchSnapshot(page,{updates:{...base,...value},closing:false});await page.evaluate(()=>poll());};
  const openUpdates=async()=>{await openSettings(page,'general');await page.locator('#updateGroup').scrollIntoViewIfNeeded();};
  await check('updates absent on older bridge: safe panel, no automatic requests and stable main CTA',async()=>{
    const initial=await box(page,'#recordButton');await openUpdates();
    assert.equal(await page.locator('#updateCheck').isDisabled(),true);assert.equal(await page.locator('#updateCurrent').textContent(),'尚未获取');
    assert.equal((await calls(page,'update_action')).length,0);await page.keyboard.press('Escape');await sheet(page).waitFor({state:'hidden'});
    const after=await box(page,'#recordButton');assert.deepEqual(after,initial);
    assert.equal(await page.locator('#settingsButton').evaluate(n=>n.classList.contains('badge')),false);
    await updates({});assert.equal(await page.locator('#updateCurrent').textContent(),'v0.6.0-preview.3');
    assert.deepEqual(await box(page,'#recordButton'),initial);await screen(page,'updates-home-720x520');
  });
  await check('startup availability is a badge on the gear, the 通用 tab and the update heading, without a modal or capture interruption',async()=>{
    await updates({state:'available',latest_version:'0.7.0'});
    assert.equal(await page.locator('#settingsButton').evaluate(n=>n.classList.contains('badge')),true);
    assert.equal(await page.locator('#settingsButton').getAttribute('title'),'设置 · 有新版本 v0.7.0');
    assert.equal(await page.locator('#settingsButton').getAttribute('aria-label'),'设置 · 有新版本 v0.7.0');
    assert.equal(await page.locator('#tabGeneral').evaluate(n=>n.classList.contains('badge')),true);
    assert.equal(await page.locator('#updateGroup').evaluate(n=>n.classList.contains('badge-text')),true);
    assert.equal(await sheet(page).isVisible(),false);
    assert.equal(await page.locator('#recordButton').isEnabled(),true);
    assert.equal((await calls(page,'update_action')).length,0);
    await screen(page,'updates-startup-available');await updates({});
    assert.equal(await page.locator('#settingsButton').evaluate(n=>n.classList.contains('badge')),false);
    assert.equal(await page.locator('#settingsButton').getAttribute('title'),'设置');
  });
  await check('stable is default and opening the panel does not check; explicit check and cancel use bridge',async()=>{
    await openUpdates();assert.equal(await page.locator('#updateChannel').inputValue(),'stable');
    assert.equal((await calls(page,'update_action')).length,0);await screen(page,'updates-idle-light');
    await page.locator('#updateCheck').click();await page.waitForFunction(()=>document.querySelector('#updateStatus').textContent==='正在检查更新');
    assert.deepEqual((await calls(page,'update_action')).at(-1).args,[{action:'check',include_prerelease:false}]);
    assert.equal(await page.locator('#updateChannel').isDisabled(),true);await page.locator('#updateCancel').click();
    await page.waitForFunction(()=>document.querySelector('#updateStatus').textContent==='尚未检查更新');
    assert.equal((await calls(page,'update_action')).at(-1).args[0].action,'cancel');
  });
  await check('latest, no release and release notes states are concrete; notes cannot inject HTML',async()=>{
    await updates({state:'current',latest_version:'0.6.0-preview.3'});assert.equal(await page.locator('#updateStatus').textContent(),'已是当前频道的最新版本');
    assert.equal(await page.locator('#updateDownload').isVisible(),false);
    await updates({state:'no_release'});assert.equal(await page.locator('#updateLatest').textContent(),'暂无发布');
    await updates({state:'available',latest_version:'0.7.0',notes:'改进时间轴拖动与操作记录的可读性。\n修复回看窗口关闭时的状态同步。\n<script>window.__badRelease=true</script>',total_bytes:251658240,release_url:'https://github.com/Elkhiffa/think-aloud-recorder/releases/tag/v0.7.0'});
    assert.equal(await page.locator('#updateLatest').textContent(),'v0.7.0');assert.ok((await page.locator('#updateSize').textContent()).includes('240.0 MiB'));
    assert.ok((await page.locator('#updateNotes').textContent()).includes('<script>'));assert.equal(await page.locator('#updateNotes script').count(),0);
    assert.equal(await page.evaluate(()=>window.__badRelease),undefined);
    await page.locator('#updateRelease').click();assert.equal((await calls(page,'update_action')).at(-1).args[0].action,'open_release');
    await screen(page,'updates-available-light');
  });
  await check('switching channel is explicit, requires a fresh check and never saves recording presets',async()=>{
    const count=(await calls(page,'update_action')).length;
    await page.locator('#updateChannel').selectOption('preview');assert.equal((await calls(page,'update_action')).length,count);
    assert.equal(await page.locator('#updateDownload').isDisabled(),true);
    assert.equal(await page.locator('#sheetMessage').innerText(),'','the channel is not a pending settings edit');
    await page.evaluate(()=>poll());assert.equal(await page.locator('#updateChannel').inputValue(),'preview');
    await page.locator('#updateCheck').click();assert.deepEqual((await calls(page,'update_action')).at(-1).args,[{action:'check',include_prerelease:true}]);
    assert.equal((await calls(page,'save_preset')).length+(await calls(page,'save_general')).length,0);await page.locator('#updateCancel').click();
  });
  await check('download progress is determinate when sized, cancellable and leaves recording available',async()=>{
    await updates({state:'available',latest_version:'0.7.0',total_bytes:251658240,notes:'改进时间轴拖动与操作记录的可读性。'});
    await page.locator('#updateDownload').click();await page.waitForFunction(()=>document.querySelector('#updateStatus').textContent==='正在下载更新');
    assert.equal((await calls(page,'update_action')).at(-1).args[0].action,'download');
    await updates({state:'downloading',latest_version:'0.7.0',downloaded_bytes:100663296,total_bytes:251658240,notes:'改进时间轴拖动与操作记录的可读性。'});
    assert.equal(await page.locator('#updateProgress').evaluate(n=>n.value),40);
    assert.equal(await page.locator('#recordButton').isDisabled(),false);await screen(page,'updates-downloading-light');
    await page.locator('#wizardCancel').click();await sheet(page).waitFor({state:'hidden'});assert.equal(await page.locator('#recordButton').isEnabled(),true);
    await openUpdates();assert.equal(await page.locator('#updateProgress').evaluate(n=>n.value),40);
    await updates({state:'downloading',latest_version:'0.7.0',downloaded_bytes:12345});assert.equal(await page.locator('#updateProgress').getAttribute('value'),null);
    await page.locator('#updateCancel').click();assert.equal((await calls(page,'update_action')).at(-1).args[0].action,'cancel');
    await updates({state:'verifying',latest_version:'0.7.0',total_bytes:100,downloaded_bytes:100});
    assert.equal(await page.locator('#updateInstall').isVisible(),false);assert.equal(await page.locator('#updateCancel').isVisible(),false);
  });
  await check('network failure is readable, supports explicit retry and does not affect capture CTA',async()=>{
    await updates({state:'error',latest_version:'0.7.0',error:'无法连接 GitHub，请检查网络后重试。'});
    assert.equal(await page.locator('#updateError').isVisible(),true);assert.equal(await page.locator('#updateDownload').textContent(),'重试下载');
    await page.locator('#updateDownload').click();assert.equal((await calls(page,'update_action')).at(-1).args[0].action,'download');
    await updates({state:'idle'});await page.evaluate(()=>window.__syntheticFixture.updateFailure='更新服务器暂时不可用。');
    await page.locator('#updateCheck').click();await page.waitForFunction(()=>document.querySelector('#updateError').textContent==='更新服务器暂时不可用。');
    assert.equal(await page.locator('#recordButton').isDisabled(),false);assert.equal(await page.locator('#updateCheck').isDisabled(),false);
    await screen(page,'updates-error-light');await page.evaluate(()=>window.__syntheticFixture.updateFailure='');
    await page.locator('#updateCheck').click();await page.locator('#updateCancel').click();
  });
  await check('verified installation uses backend blockers and exact review count, survives polling and races',async()=>{
    const ready={state:'ready',latest_version:'0.7.0',can_install:false,review_count:2,notes:'改进时间轴拖动与操作记录的可读性。\n新增软件内更新。',total_bytes:251658240,install_blockers:['还有场次正在整理或排队，请等待完成。','本地模型正在下载或校验，请先暂停并等待文件保存。']};
    await updates(ready);assert.equal(await page.locator('#updateInstall').isDisabled(),true);
    assert.equal(await page.locator('#updateCloseSummary').textContent(),'将关闭记录器和 2 个回看窗口。');
    assert.equal(await page.locator('#updateBlockers li').count(),2);await screen(page,'updates-blocked-light');
    await updates({...ready,can_install:true,install_blockers:['还有场次正在整理或排队，请等待完成。']});assert.equal(await page.locator('#updateInstall').isDisabled(),true);
    await updates({...ready,can_install:true,install_blockers:[]});assert.equal(await page.locator('#updateInstall').isDisabled(),false);
    await page.evaluate(()=>window.__syntheticFixture.updateFailure='请先结束录制并等待录像保存完成。');
    await page.locator('#updateInstall').click();await page.waitForFunction(()=>document.querySelector('#updateError').textContent==='请先结束录制并等待录像保存完成。');
    assert.equal(await page.locator('#updateInstall').isDisabled(),false);await page.evaluate(()=>window.__syntheticFixture.updateFailure='');
    await page.locator('#updateInstall').click();assert.equal((await calls(page,'update_action')).at(-1).args[0].action,'install');
    assert.equal(await page.locator('#updateInstall').isDisabled(),true);
    await updates({...ready,can_install:true,install_blockers:[],error:'回看窗口未能关闭，请重试。'});
    assert.equal(await page.locator('#updateInstall').isDisabled(),false);assert.equal(await page.locator('#updateError').textContent(),'回看窗口未能关闭，请重试。');
  });
  await check('unconfirmed cancellation can retry after install acceptance and cannot imply safe shutdown',async()=>{
    await updates({state:'ready',latest_version:'0.7.0',can_install:true});await page.locator('#updateInstall').click();
    await patchSnapshot(page,{closing:true,updates:{...base,state:'ready',latest_version:'0.7.0',cancel_pending:true,error:'更新助手尚未确认取消。应用已阻止关闭，请点击“重试取消”。'}});await page.evaluate(()=>poll());
    assert.equal(await page.locator('#updateStatus').textContent(),'取消尚未确认');assert.equal(await page.locator('#updateCancel').textContent(),'重试取消');
    assert.equal(await page.locator('#updateCancel').isEnabled(),true);assert.equal(await page.locator('#updateInstall').isVisible(),false);
    assert.ok(!(await page.locator('#homeStatus').textContent()).includes('安全关闭'));assert.ok(!(await page.locator('#jobDetail').textContent()).includes('自动关闭'));
    await page.evaluate(()=>window.__syntheticFixture.updateFailure='取消标记暂时无法保存，请重试。');await page.locator('#updateCancel').click();
    await page.waitForFunction(()=>document.querySelector('#updateError').textContent==='取消标记暂时无法保存，请重试。');assert.equal(await page.locator('#updateCancel').isEnabled(),true);
    await page.evaluate(()=>window.__syntheticFixture.updateFailure='');await page.locator('#updateCancel').click();
    assert.deepEqual((await calls(page,'update_action')).at(-1).args,[{action:'cancel'}]);assert.equal(await page.locator('#updateStatus').textContent(),'取消尚未确认');
    await screen(page,'updates-cancel-unconfirmed-light');
    await page.evaluate(()=>window.__syntheticFixture.confirmUpdateCancel=true);await page.locator('#updateCancel').click();
    await page.waitForFunction(()=>document.querySelector('#updateCancel').classList.contains('hidden'));
    assert.equal(await page.locator('#updateError').textContent(),'已取消这次安装，当前版本保留。');assert.equal(await page.locator('#recordButton').isEnabled(),true);
  });
  await check('previous update results survive idle polling with selectable backup and recovery instructions',async()=>{
    const names={failed:'上次更新未完成',rolled_back:'上次更新已回滚',recovery_required:'上次更新需要恢复',startup_unconfirmed:'上次更新尚未确认启动',complete:'上次更新已完成'};
    for(const [state,title] of Object.entries(names)){
      await updates({last_install:{state,version:'0.7.0',message:'合成测试结果：'+state,time:1790130434,backup_path:'D:\\synthetic-only\\事务目录\\backup'}});
      assert.equal(await page.locator('#updateLastResult').isVisible(),true);assert.equal(await page.locator('#updateLastTitle').textContent(),title);
      assert.equal(await page.locator('#updateLastMessage').textContent(),'合成测试结果：'+state);await page.evaluate(()=>poll());assert.equal(await page.locator('#updateLastTitle').textContent(),title);
    }
    await updates({last_install:{state:'recovery_required',version:'0.7.0',message:'更新未完成，请使用保留的安装助手恢复；不要删除备份。',time:1790130434,backup_path:'D:\\synthetic-only\\事务目录\\backup'}});
    assert.ok((await page.locator('#updateRecoveryHint').textContent()).includes('docs/updates.md'));
    assert.equal(await page.locator('#updateRecoveryArea').isVisible(),false);await page.locator('#updateBackupPath').click();await page.keyboard.press('Control+A');
    assert.equal(await page.locator('#updateBackupPath').evaluate(n=>n.selectionEnd-n.selectionStart),await page.locator('#updateBackupPath').evaluate(n=>n.value.length));
    await page.evaluate(()=>poll());assert.equal(await page.locator('#updateBackupPath').evaluate(n=>n.selectionEnd-n.selectionStart),await page.locator('#updateBackupPath').evaluate(n=>n.value.length));
    await screen(page,'updates-previous-recovery-light');
    await updates({last_install:{state:'rolled_back',version:'0.7.0',message:'新版本未通过检查，已恢复旧版本；备份和报告保留。',time:1790130434,backup_path:'D:\\synthetic-only\\事务目录\\backup'}});await screen(page,'updates-previous-rollback-light');
    await updates({last_install:{state:'recovery_required',version:'0.7.0',time:1790130434,backup_path:'D:\\synthetic-only\\事务目录\\backup',recovery_path:'D:\\synthetic-only\\事务目录\\恢复更新前版本.cmd',message:'更新未完成，请使用保留的安装助手恢复；不要删除备份。'}});
    assert.equal(await page.locator('#updateRecoveryValue').getAttribute('readonly'),'');await page.locator('#updateRecoveryValue').click();await page.keyboard.press('Control+A');
    assert.ok(await page.locator('#updateRecoveryValue').evaluate(n=>n.selectionEnd===n.value.length));
    assert.ok((await page.locator('#updateRecoveryHint').textContent()).includes('双击下面的恢复文件'));await screen(page,'updates-recovery-file-light');
    await assertInsideViewport(page,'#sheet');
    assert.equal(await page.locator('#sheet').evaluate(n=>n.scrollWidth<=n.clientWidth+1),true);assert.equal(await page.locator('#wizardBody').evaluate(n=>n.scrollWidth<=n.clientWidth+1),true);
    await page.locator('#updateRecoveryValue').scrollIntoViewIfNeeded();await assertInsideViewport(page,'#updateRecoveryValue');await screen(page,'updates-recovery-file-720x520');
  });
  await check('update panel scrolls inside the 720×520 window with a reachable footer and no overflow',async()=>{
    await page.locator('#wizardCancel').click();await sheet(page).waitFor({state:'hidden'});
    await updates({state:'ready',latest_version:'0.7.0',current_version:'0.6.0-preview.3',can_install:false,review_count:3,install_blockers:['还有场次正在整理或排队，请等待完成。'],notes:Array.from({length:25},(_,i)=>(i+1)+'. 合成测试更新说明：保留原有资料库与录制设置。').join('\n')});
    await noHorizontalOverflow(page);await screen(page,'updates-home-long-notes-720x520');await openSettings(page,'general');
    await assertInsideViewport(page,'#sheet');await assertInsideViewport(page,'.sheet-foot');
    assert.equal(await page.locator('#sheet').evaluate(n=>n.scrollWidth<=n.clientWidth+1),true);
    await page.locator('#wizardBody').hover();await page.mouse.wheel(0,1200);await page.waitForFunction(()=>document.querySelector('#wizardBody').scrollTop>0);
    await page.locator('#updateInstall').scrollIntoViewIfNeeded();await assertInsideViewport(page,'#updateInstall');
    assert.ok((await box(page,'#updateInstall')).y+(await box(page,'#updateInstall')).height<=(await box(page,'.sheet-foot')).y+1,'install button is not under the footer');
    await screen(page,'updates-long-notes-720x520');
    await page.keyboard.press('Escape');await sheet(page).waitFor({state:'hidden'});
  });
  await page.close();
}
