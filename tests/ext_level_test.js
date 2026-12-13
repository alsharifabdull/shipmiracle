// The panel has no gate-level switch any more (public-polish audit, 10 Dec 2026): the pill was never drawn, and its handler wrote config/flow.json and ran `git commit` in the engine clone.
// Run: node tests/ext_level_test.js. Safe mode (the Autopilot line) goes through safeArgv / `shipm playbook set level` in the owner terminal (tests/panel_v3_rev2_test.js).
require('./shipmiracle_isolation').apply();   // test isolation: fresh HOME/SHIPMIRACLE_HOME/CONFIG/STATE unless already temp
const Module = require('module'); const path = require('path'); const fs = require('fs'); const os = require('os');
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'shipmiracle-lv-'));
const ST = path.join(tmp, 'state'), WSD = path.join(tmp, 'ws'), CFG = path.join(WSD, 'config', 'flow.json');
for (const d of [ST, path.join(WSD, 'config')]) fs.mkdirSync(d, { recursive: true });
Object.assign(process.env, { SHIPMIRACLE_TEST: '1', SHIPMIRACLE_EXT_STATE: ST, SHIPMIRACLE_EXT_WS: WSD, SHIPMIRACLE_EXT_DEV: path.join(tmp, 'Dev'), SHIPMIRACLE_DIAG_DIR: path.join(tmp, 'diag'), SHIPMIRACLE_HEAL_MS: '99999999' });
const gitCalls = [], otherCalls = []; let projects = [];
const mk = (name, state, held) => ({ name, dir: '/d/' + name, stack: 'web', state, agents: [], tokens: {}, ideas: { open: [], evaluated: [], done: 0, dropped: 0 }, held: !!held });
const proxy = () => new Proxy(function () {}, { get: (t, k) => k === 'then' ? undefined : (k === 'dispose' ? () => {} : proxy()), apply: () => proxy() });
const vscode = new Proxy({}, { get: (t, k) => {
  if (k === 'window') return new Proxy({}, { get: (w, kk) => {
    if (kk === 'terminals') return [];
    if (kk === 'registerWebviewViewProvider') return (id, prov) => { module.provider = prov; return { dispose() {} }; };
    if (kk === 'activeTerminal') return undefined;
    return proxy(); } });
  if (k === 'commands') return { registerCommand: () => ({ dispose() {} }), executeCommand: async () => {} };
  if (k === 'Uri') return { parse: s => ({ s }), file: f => ({ fsPath: f }) };
  if (k === 'ThemeIcon' || k === 'ThemeColor') return function (n) { this.n = n; };
  if (k === 'ViewColumn') return { Active: 1 };
  if (k === 'StatusBarAlignment') return { Left: 1 };
  return proxy(); } });
const fakeExec = (cmd, args, opts, cb) => {
  cb = cb || opts;
  if (/git$/.test(cmd)) { gitCalls.push({ cmd, args }); cb(null, '[main abc] ok', ''); return {}; }
  otherCalls.push({ cmd, args }); cb(null, '', ''); return {};
};
const real = Module._load;
Module._load = function (req, parent, ...r) {
  if (req === 'vscode') return vscode;
  if (req === 'child_process') return { execFile: fakeExec };
  if (req === './data') return { collect: async () => ({ projects, plan: {}, guard: {}, ask: null }) };
  return real.call(this, req, parent, ...r); };
const PANEL = path.join(__dirname, '../vscode-ext/shipmiracle-panel');
const ext = require(path.join(PANEL, 'extension.js'));
let fails = 0; const check = (n, c, info = '') => { console.log((c ? 'PASS ' : 'FAIL ') + n + (c ? '' : ' ' + info)); if (!c) fails++; };
const wait = ms => new Promise(r => setTimeout(r, ms));
const notice = () => { try { return JSON.parse(fs.readFileSync(path.join(ST, 'project-notice.json'), 'utf8')).text; } catch (e) { return null; } };
const events = () => { try { return fs.readFileSync(path.join(ST, 'flow-events.jsonl'), 'utf8').split('\n').filter(Boolean).map(l => JSON.parse(l)); } catch (e) { return []; } };
const ORIG = '{\n  "default": "strict",\n  "projects": {"a": "warn"}\n}\n';
(async () => {
  ext.activate({ subscriptions: [], globalState: { get() {}, update() {} } });
  await wait(300);
  let handler; const view = { webview: { options: {}, set html(v) {}, get html() { return ''; }, onDidReceiveMessage: f => { handler = f; return { dispose() {} }; } }, visible: true, onDidChangeVisibility: () => ({ dispose() {} }), onDidDispose: () => ({ dispose() {} }) };
  module.provider.resolveWebviewView(view); await wait(300);
  const extSrc = fs.readFileSync(path.join(PANEL, 'extension.js'), 'utf8'), panelSrc = fs.readFileSync(path.join(PANEL, 'panel.js'), 'utf8');
  const noComments = s => s.replace(/^\s*\/\/.*$/gm, '');
  // 1. the code is gone
  check('panel.js has no levelPill, no data-level button and posts no message of type level', !/levelPill/.test(panelSrc) && !/data-level/.test(panelSrc) && !/type:\s*'level'/.test(panelSrc));
  check('extension.js has no levelAction and no handler for a message of type level', !/levelAction/.test(extSrc) && !/m\.type\s*===\s*'level'/.test(extSrc));
  check('extension.js has no git commit call (the panel never commits in the engine clone)', !/['"]commit['"]/.test(extSrc) && !/\bcommit\s+-m\b/.test(extSrc));
  check('extension.js code never touches config/flow.json', !/flow\.json/.test(noComments(extSrc)));
  check('Safe mode still goes through the owner terminal (safeArgv and playbook are still in the extension)', /safeArgv/.test(extSrc) && /playbook/.test(extSrc));
  // 2. behaviour: a message of type level does nothing, whatever it carries
  fs.writeFileSync(CFG, ORIG); projects = [mk('b', 'idle', false)]; gitCalls.length = 0; otherCalls.length = 0;
  for (const m of [{ type: 'level', project: 'b', level: 'warn' }, { type: 'level', project: 'b', to: 'warn' }, { type: 'level', project: null, level: 'x' }, { type: 'level' }]) {
    try { await handler(m); } catch (e) { check('a level message never throws into the host', false, String(e)); }
  }
  await wait(300);
  check('a message of type level: flow.json byte-identical, no git or other process started, no notice, no event',
    fs.readFileSync(CFG, 'utf8') === ORIG && gitCalls.length === 0 && otherCalls.length === 0 && notice() === null && events().length === 0, JSON.stringify({ gitCalls, otherCalls: otherCalls.slice(0, 3) }));
  fs.rmSync(tmp, { recursive: true, force: true });
  console.log(fails ? '\nFAILED: ' + fails : '\nALL PASS'); process.exit(fails ? 1 : 0);
})().catch(e => { console.error('test crashed:', e); process.exit(2); });
