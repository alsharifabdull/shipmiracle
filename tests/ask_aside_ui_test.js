// "Ask aside" on the project card in real headless Chrome (light theme) at the widths of a VS Code side bar: 240, 260, 280, 300, 320, 340 and 420 px.
// A real user's narrow side bar hid the quiet button (it used to disappear below 300 px). Now it stays on the card down to 260 px; below that it is a "..." menu item.
// Checks, per width and per card (chat open / no chat open): the button is visible or not, inside its card, tall enough (26 px), the primary button keeps a readable width,
// no horizontal overflow; with no chat open it is disabled and its tooltip/aria-label give the reason; the menu item "Ask aside" is always in the "..." menu with the same state.
// Clicking posts {type:'ask', op:'aside'} (behaviour unchanged: the extension types /btw and never presses Enter). Screenshots go to reports/screens/ask-aside-<width>.png.
// Needs Google Chrome; skips if it is missing. Run: node tests/ask_aside_ui_test.js
const fs = require('fs'), path = require('path'), os = require('os');
const H = require('./chrome_helper'), CHROME = H.CHROME;
if (!fs.existsSync(CHROME)) { console.log('SKIP no Chrome'); process.exit(0); }
const { html } = require(path.join(__dirname, '../vscode-ext/shipmiracle-panel/panel.js'));
const SHOTS = path.join(__dirname, '../reports/screens'); fs.mkdirSync(SHOTS, { recursive: true });
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'shipmiracle-ask-aside-'));
const base = { dir: '/x', stack: 'web', state: 'idle', message: '', agents: [], model: '', next: '', dirty: 0, ahead: 0, pushFailed: false, lastCommit: Date.now() / 1000 - 7200, tokens: { claudeDay: 12000, claudeWeek: 1 }, live: null, held: false, active: false, ci: null, team: { count: 11, bad: [] } };
const ps = [
  { ...base, name: 'chat-open-app', chatOpen: true },
  { ...base, name: 'chat-closed-app', chatOpen: false }
];
const THEME = { '--vscode-foreground': '#3b3b3b', '--vscode-descriptionForeground': '#717171', '--vscode-panel-border': 'rgba(128,128,128,.35)', '--vscode-editorWidget-background': '#ffffff', '--vscode-sideBar-background': '#f8f8f8', '--vscode-button-background': '#005fb8', '--vscode-button-foreground': '#ffffff', '--vscode-focusBorder': '#005fb8' };
const page = html({ plan: { meters: [] }, guard: { on: true }, projects: ps, ask: null, levelSwitch: { ok: true, why: '' } }, {})
  .replace('</head>', `<style>:root{${Object.entries(THEME).map(([k, v]) => k + ':' + v).join(';')}}html,body{background:${THEME['--vscode-sideBar-background']}}</style></head>`);
const file = path.join(tmp, 'p.html'); fs.writeFileSync(file, page);
const port = 9500 + Math.floor(Math.random() * 300);
const { chrome, kill: killChrome } = H.launch({ port, size: '480,1000' });
let fails = 0; const check = (n, c, info = '') => { console.log((c ? 'PASS ' : 'FAIL ') + n + (c ? '' : ' ' + info)); if (!c) fails++; };
const sleep = ms => new Promise(r => setTimeout(r, ms));
const WIDTHS = [240, 260, 280, 300, 320, 340, 420];
(async () => {
  let tabs; for (let i = 0; i < 60; i++) { try { tabs = await (await fetch(`http://127.0.0.1:${port}/json`)).json(); if (tabs.some(t => t.type === 'page')) break; } catch (e) { /* not up yet */ } await sleep(250); }
  const ws = new WebSocket(tabs.find(t => t.type === 'page').webSocketDebuggerUrl); await new Promise(r => ws.addEventListener('open', r));
  let id = 0; const pend = {}; ws.addEventListener('message', m => { const d = JSON.parse(m.data); if (d.id && pend[d.id]) { pend[d.id](d); delete pend[d.id]; } });
  const cdp = (method, params = {}) => new Promise(r => { const i = ++id; pend[i] = r; ws.send(JSON.stringify({ id: i, method, params })); });
  const ev = async expr => { const r = await cdp('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true }); if (r.result.exceptionDetails) throw new Error(JSON.stringify(r.result.exceptionDetails.exception || r.result.exceptionDetails)); return r.result.result.value; };
  await cdp('Page.enable');
  await cdp('Page.addScriptToEvaluateOnNewDocument', { source: `window.__msgs = []; window.acquireVsCodeApi = () => ({ postMessage: m => window.__msgs.push(m), getState: () => JSON.parse(sessionStorage.getItem('st') || 'null'), setState: s => sessionStorage.setItem('st', JSON.stringify(s)) });` });
  const MEASURE = `(() => {
    const out = {}; const doc = document.documentElement;
    document.querySelectorAll('.card').forEach(c => {
      const name = c.querySelector('[data-primary]').getAttribute('data-project'), cr = c.getBoundingClientRect();
      const a = c.querySelector('.brow .btn.aside'), pr = c.querySelector('.brow [data-primary]'), mi = c.querySelector('.menu .askmi'), more = c.querySelector('.brow .btn.more');
      const shown = n => !!n && getComputedStyle(n).display !== 'none' && n.getClientRects().length > 0;
      const r = n => { const b = n.getBoundingClientRect(); return { l: Math.round(b.left), r: Math.round(b.right), w: Math.round(b.width), h: Math.round(b.height) }; };
      const bad = []; c.querySelectorAll('.brow *').forEach(n => { if (shown(n) && n.getBoundingClientRect().right > cr.right + 0.5) bad.push(n.className || n.tagName); });
      out[name] = { shown: shown(a), rect: shown(a) ? r(a) : null, text: a ? a.textContent.trim() : null, disabled: a ? a.disabled : null, title: a ? a.title : '', aria: a ? a.getAttribute('aria-label') : '',
        prim: r(pr), primText: pr.textContent.trim(), primClipped: pr.scrollWidth > pr.clientWidth + 1, aClipped: shown(a) && a.scrollWidth > a.clientWidth + 1, more: r(more), card: r(c), bad,
        mi: mi ? { shownInMenu: getComputedStyle(mi).display !== 'none', disabled: mi.disabled, title: mi.title, text: mi.textContent.trim() } : null };
    });
    out.__page = { sw: doc.scrollWidth <= doc.clientWidth + 1, w: doc.clientWidth };
    return out; })()`;
  const res = {};
  for (const W of WIDTHS) {
    await cdp('Emulation.setDeviceMetricsOverride', { width: W, height: 900, deviceScaleFactor: 2, mobile: false });
    await cdp('Page.navigate', { url: 'file://' + file + '?tab=projects' }); await sleep(500);
    const m = res[W] = await ev(MEASURE); const T = `[${W}px] `;
    const open = m['chat-open-app'], closed = m['chat-closed-app'];
    const wantShown = W >= 260;
    check(T + 'no horizontal overflow of the page and nothing in the button row leaves its card', m.__page.sw && open.bad.length === 0 && closed.bad.length === 0, JSON.stringify([m.__page, open.bad, closed.bad]));
    check(T + `Ask aside button ${wantShown ? 'is shown' : 'is hidden (the menu item takes over)'} on the card with a chat open and on the card without`, open.shown === wantShown && closed.shown === wantShown, JSON.stringify([open.shown, closed.shown]));
    check(T + 'the "..." menu has the Ask aside item at every width (it is the only way in below 260 px)', !!open.mi && !!closed.mi && open.mi.text === 'Ask aside', JSON.stringify([open.mi, closed.mi]));
    check(T + 'menu item state matches: enabled with a chat open; disabled, with the reason, with no chat open', open.mi.disabled === false && closed.mi.disabled === true && /Open the chat-closed-app chat first/.test(closed.mi.title), JSON.stringify([open.mi, closed.mi]));
    if (wantShown) {
      check(T + 'button is 28 px high (card button row), inside its card, text is not cut off', [open, closed].every(x => x.rect.h === 28 && x.rect.r <= x.card.r && x.rect.l >= x.card.l && !x.aClipped), JSON.stringify([open.rect, closed.rect, open.aClipped, closed.aClipped]));
      check(T + 'the primary button keeps room for its label (Open chat / Show chat not cut off, at least 70 px)', [open, closed].every(x => !x.primClipped && x.prim.w >= 70), JSON.stringify([open.prim, open.primText, open.primClipped, closed.prim, closed.primText, closed.primClipped]));
      check(T + 'chat open: the button is enabled and its tooltip is the /btw explanation; no chat open: disabled, the tooltip and the aria-label say why',
        open.disabled === false && /Types \/btw into this chat/.test(open.title) && closed.disabled === true && /Open the chat-closed-app chat first/.test(closed.title) && /Open the chat-closed-app chat first/.test(closed.aria), JSON.stringify([open.title, open.disabled, closed.title, closed.aria, closed.disabled]));
      check(T + 'the button row is one line: primary, Ask aside and "..." sit side by side', [open, closed].every(x => x.prim.r <= x.rect.l + 1 && x.rect.r <= x.more.l + 1), JSON.stringify([open.prim, open.rect, open.more]));
    }
    const shot = await cdp('Page.captureScreenshot', { format: 'png', clip: { x: 0, y: 0, width: W, height: 560, scale: 1 } });
    fs.writeFileSync(path.join(SHOTS, 'ask-aside-' + W + '.png'), Buffer.from(shot.result.data, 'base64'));
  }
  // behaviour unchanged: a click on the enabled button posts the ask/aside message; a disabled button posts nothing
  await cdp('Emulation.setDeviceMetricsOverride', { width: 280, height: 900, deviceScaleFactor: 2, mobile: false });
  await cdp('Page.navigate', { url: 'file://' + file + '?tab=projects' }); await sleep(500);
  await ev(`document.querySelector('.card .brow .btn.aside:not(:disabled)').click()`);
  const sent = await ev('JSON.stringify(window.__msgs)').then(JSON.parse);
  check('[280px] clicking the enabled button posts {type:"ask", op:"aside", project} and nothing else', sent.length === 1 && sent[0].type === 'ask' && sent[0].op === 'aside' && sent[0].project === 'chat-open-app', JSON.stringify(sent));
  await ev(`window.__msgs.length = 0; document.querySelector('.card .brow .btn.aside:disabled').click()`);
  check('[280px] a disabled button posts nothing', (await ev('window.__msgs.length')) === 0);
  console.log('RENDER ' + JSON.stringify(Object.fromEntries(WIDTHS.map(W => [W, { openShown: res[W]['chat-open-app'].shown, closedShown: res[W]['chat-closed-app'].shown, askW: res[W]['chat-open-app'].rect && res[W]['chat-open-app'].rect.w, primW: res[W]['chat-open-app'].prim.w, text: res[W]['chat-open-app'].text }]))));
  console.log(fails ? '\nFAILED: ' + fails : '\nALL PASS'); ws.close(); killChrome(); process.exit(fails ? 1 : 0);
})().catch(e => { console.error('test crashed:', e.message); killChrome(); process.exit(2); });
