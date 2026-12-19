// The panel side of the project listing rule (19 Dec 2026): data.js collect() lists only registry role `project` folders (plus the Ideas inbox helper, which is never a card),
// worktree folders and junk .git are never cards, a missing or damaged registry falls back to the real-repo scan, the panel carries ONE quiet "N folders not added" line,
// and its Add button only TYPES `shipm registry set NAME role project` (never Enter). The Python side is tests/projects_roles_test.py (it also checks listing.js against projects.py).
// Run: node tests/projects_roles_ui_test.js
require('./shipmiracle_isolation').apply();
const Module = require('module'), path = require('path'), fs = require('fs'), os = require('os'), crypto = require('crypto'), { execFileSync } = require('child_process');
const tmp = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'shipmiracle-roles-ui-')));
const ST = path.join(tmp, 'state'), WSD = path.join(tmp, 'ws'), DEV = path.join(tmp, 'Dev'), CFG = path.join(tmp, 'cfg');
for (const d of [ST, path.join(WSD, 'config'), path.join(WSD, 'bin'), DEV, CFG, path.join(tmp, 'home')]) fs.mkdirSync(d, { recursive: true });
fs.writeFileSync(path.join(WSD, 'bin', 'shipm'), '#!/bin/bash\necho \'{"v":1,"playbook":null,"caps":{}}\'\n', { mode: 0o755 });      // stand-in engine for `report panel`
delete process.env.CLAUDECODE;
Object.assign(process.env, { SHIPMIRACLE_TEST: '1', SHIPMIRACLE_EXT_STATE: ST, SHIPMIRACLE_EXT_WS: WSD, SHIPMIRACLE_EXT_DEV: DEV, SHIPMIRACLE_CONFIG: CFG, SHIPMIRACLE_HOME: path.join(tmp, 'home'), SHIPMIRACLE_STATE: ST,
  SHIPMIRACLE_DIAG_DIR: path.join(tmp, 'diag'), SHIPMIRACLE_HEAL_MS: '99999999' });
const GIT = { ...process.env, GIT_AUTHOR_NAME: 't', GIT_AUTHOR_EMAIL: 't@example.com', GIT_COMMITTER_NAME: 't', GIT_COMMITTER_EMAIL: 't@example.com' };
const git = (cwd, ...a) => execFileSync('git', a, { cwd, env: GIT, stdio: ['ignore', 'pipe', 'pipe'] });
const repo = n => { const d = path.join(DEV, n); fs.mkdirSync(d); git(d, 'init', '-q', '-b', 'main'); git(d, 'commit', '-q', '--allow-empty', '-m', 'first'); return d; };
const pid = d => crypto.createHash('sha256').update('shipmiracle-project:' + fs.realpathSync(d)).digest('hex').slice(0, 12);
let fails = 0; const check = (n, c, info = '') => { console.log((c ? 'PASS ' : 'FAIL ') + n + (c ? '' : ' ' + info)); if (!c) fails++; };
const wait = ms => new Promise(r => setTimeout(r, ms));

const alpha = repo('alpha'), sandbox = repo('sandbox'), ideas = repo('ideas'), loose = repo('loose'), shaj = repo('Orion');
git(shaj, 'worktree', 'add', '-q', path.join(DEV, 'Orion-calendar'), '-b', 'calendar');
fs.mkdirSync(path.join(DEV, 'emptygit', '.git'), { recursive: true });
fs.mkdirSync(path.join(DEV, 'junkfile')); fs.writeFileSync(path.join(DEV, 'junkfile', '.git'), 'not a pointer\n');
fs.mkdirSync(path.join(DEV, 'ctl\x07x', '.git'), { recursive: true });
const regFile = path.join(CFG, 'registry.json');
const writeReg = o => fs.writeFileSync(regFile, typeof o === 'string' ? o : JSON.stringify(o));
const ent = role => (role === undefined ? { name: 'x' } : { name: 'x', role });

const L = require(path.join(__dirname, '../vscode-ext/shipmiracle-panel/listing.js'));
const D = require(path.join(__dirname, '../vscode-ext/shipmiracle-panel/data.js'));

(async () => {
  // fresh install: no registry file
  let l = L.listing(DEV);
  check('fresh (no registry file): every real repo, no worktree folder, no junk, no control-character name', l.mode === 'fresh' && l.names.join() === ['Orion', 'alpha', 'ideas', 'loose', 'sandbox'].join(), JSON.stringify(l));
  check('fresh: the worktree folder and junk are named as unlisted with their reason', l.unlisted.some(u => u.name === 'Orion-calendar' && u.reason === 'worktree' && u.detail === 'Orion') && l.unlisted.some(u => u.name === 'emptygit' && u.reason === 'not-a-repo') && l.unlisted.some(u => u.name === 'junkfile'), JSON.stringify(l.unlisted));
  check('listProjectNames(dev) is the same list', D.listProjectNames(DEV).join() === l.names.join());
  // registry: alpha project, Orion project (no role field), sandbox + ideas helpers; loose not registered
  writeReg({ v: 1, projects: { [pid(alpha)]: ent('project'), [pid(shaj)]: ent(undefined), [pid(sandbox)]: ent('helper'), [pid(ideas)]: ent('helper') } });
  l = L.listing(DEV);
  check('registry: only role project (or no role) is a card', l.mode === 'registry' && l.names.join() === 'Orion,alpha', JSON.stringify(l));
  check('registry: the helper named ideas is reported as the inbox, other helpers are not', l.inbox.join() === 'ideas' && !l.names.includes('sandbox'));
  check('registry: unlisted has helper, not-registered, worktree and not-a-repo reasons', ['sandbox:helper', 'loose:not-registered', 'Orion-calendar:worktree', 'emptygit:not-a-repo'].every(x => l.unlisted.some(u => u.name + ':' + u.reason === x)), JSON.stringify(l.unlisted));
  check('registry: a worktree folder is never "not registered" (it cannot be added)', !l.unlisted.some(u => u.name === 'Orion-calendar' && u.reason === 'not-registered'));
  // damaged registry
  for (const bad of ['{ not json', '{"v":2,"projects":{}}', '{"v":1,"projects":[]}', '{"v":1,"projects":{"a":5}}', '[]', '']) {
    writeReg(bad); l = L.listing(DEV);
    check('damaged registry ' + JSON.stringify(bad.slice(0, 22)) + ' -> mode corrupt and the scan', l.mode === 'corrupt' && l.names.includes('loose') && !l.names.includes('emptygit'), JSON.stringify(l));
  }
  writeReg({ v: 1, projects: {} });
  check('empty valid registry: nothing is a card', L.listing(DEV).names.length === 0 && L.listing(DEV).mode === 'registry');
  fs.writeFileSync(regFile, ' '.repeat(5 << 20));
  check('an oversize registry file is treated as damaged, not read', L.listing(DEV).mode === 'corrupt');
  fs.rmSync(regFile); fs.symlinkSync(path.join(tmp, 'elsewhere.json'), regFile); fs.writeFileSync(path.join(tmp, 'elsewhere.json'), JSON.stringify({ v: 1, projects: {} }));
  check('a symlinked registry is refused like the engine does (corrupt -> scan)', L.listing(DEV).mode === 'corrupt');
  fs.rmSync(regFile);
  check('unsafeName: control characters, format characters', L.unsafeName('a\u0007b') && L.unsafeName('a\u202eb') && L.unsafeName('a\nb') && !L.unsafeName('ünï-ok 2'));
  // an alias symlink is one project; the engine checkout stays hidden
  fs.symlinkSync(alpha, path.join(DEV, 'alpha-link'));
  check('alias: a symlink to a listed folder is not a second card', !L.listing(DEV).names.includes('alpha-link') && L.listing(DEV).names.filter(n => n.startsWith('alpha')).length === 1);
  fs.rmSync(path.join(DEV, 'alpha-link'));

  // collect(): the real data path
  writeReg({ v: 1, projects: { [pid(alpha)]: ent('project'), [pid(sandbox)]: ent('helper'), [pid(ideas)]: ent('helper') } });
  const d = await D.collect();
  const names = d.projects.map(p => p.name).sort();
  check('collect(): cards are the registered projects; the Ideas inbox helper is still read (special) so the Inbox line works; no other helper, no worktree, no junk', names.join() === 'alpha,ideas', names.join());
  check('collect(): ideas stays special (an Inbox line, not a card)', d.projects.find(p => p.name === 'ideas').special === 'ideas');
  check('collect(): listing says one folder is not added (loose), mode registry', d.listing && d.listing.mode === 'registry' && d.listing.count === 2 && d.listing.notAdded.join() === 'Orion,loose', JSON.stringify(d.listing));

  // the extension: ONE quiet line, Add only TYPES the command
  const sent = [], made = [];
  const proxy = () => new Proxy(function () {}, { get: (t, k) => k === 'then' ? undefined : (k === 'dispose' ? () => {} : proxy()), apply: () => proxy() });
  const vscode = new Proxy({}, { get: (t, k) => {
    if (k === 'window') return new Proxy({}, { get: (w, kk) => {
      if (kk === 'terminals') return made;
      if (kk === 'registerWebviewViewProvider') return (id, prov) => { module.provider = prov; return { dispose() {} }; };
      if (kk === 'createTerminal') return o => { const tt = { name: o.name, cwd: o.cwd, exitStatus: undefined, show() {}, sendText: (x, nl) => sent.push([x, nl]), dispose() {} }; made.push(tt); return tt; };
      return proxy(); } });
    if (k === 'workspace') return new Proxy({}, { get: (w, kk) => kk === 'getConfiguration' ? () => ({ get: () => undefined }) : proxy() });
    if (k === 'commands') return { registerCommand: () => ({ dispose() {} }), executeCommand: async () => {} };
    if (k === 'Uri') return { parse: s => ({ s }), file: f => ({ fsPath: f }) };
    if (k === 'ThemeIcon' || k === 'ThemeColor') return function (n) { this.n = n; };
    if (k === 'ViewColumn') return { Active: 1 }; if (k === 'StatusBarAlignment') return { Left: 1 };
    return proxy(); } });
  const mk = name => ({ name, dir: path.join(DEV, name), stack: 'web', state: 'idle', agents: [], tokens: { claudeDay: 0, claudeWeek: 0 }, ideas: { open: [], evaluated: [], done: 0, dropped: 0 }, held: false, cr: null, playbook: null, flow: null, next: '', lastCommit: 0, dirty: 0, health: [] });
  const LST = { mode: 'registry', notAdded: ['loose', 'we ird'], count: 2 };
  const real = Module._load;
  Module._load = function (req, parent, ...r) {
    if (req === 'vscode') return vscode;
    if (req === 'child_process') return { execFile: (cmd, args, o, cb) => { (cb || o)(null, '', ''); return {}; } };
    if (req === './data') return { collect: async () => ({ projects: [mk('alpha')], plan: {}, guard: {}, ask: null, capabilities: {}, listing: LST }) };
    return real.call(this, req, parent, ...r); };
  const ext = require(path.join(__dirname, '../vscode-ext/shipmiracle-panel/extension.js'));
  ext.activate({ subscriptions: [], globalState: { get() {}, update() {} } }); await wait(300);
  let handler, page = ''; const view = { webview: { options: {}, set html(v) { page = v; }, get html() { return page; }, onDidReceiveMessage: f => { handler = f; return { dispose() {} }; } }, visible: true, onDidChangeVisibility: () => ({ dispose() {} }), onDidDispose: () => ({ dispose() {} }) };
  module.provider.resolveWebviewView(view); await wait(500);
  check('the page has ONE quiet line "2 folders not added" with an Add button per name', (page.match(/data-listing/g) || []).length === 1 && />2 folders not added</.test(page) && /data-regadd="loose"/.test(page), page.slice(page.indexOf('data-listing') - 40, page.indexOf('data-listing') + 300));
  const send = async m => { sent.length = 0; await handler({ type: 'regadd', ...m }); await wait(80); };
  await send({ name: 'loose' });
  check('Add types `shipm registry set loose role project` (quoted argv), does NOT press Enter', sent.length === 2 && sent[1][1] === false && /^'[^']*\/bin\/shipm' 'registry' 'set' 'loose' 'role' 'project'$/.test(sent[1][0]), JSON.stringify(sent));
  check('... in a terminal opened in the projects folder', made.length === 1 && made[0].cwd === DEV, JSON.stringify(made.map(m => m.cwd)));
  for (const bad of [{ name: 'nope' }, { name: '--evil' }, { name: "x'; rm -rf ~" }, { name: 'we ird' }, { name: '' }, { name: 42 }, {}, { name: '.hidden' }]) { await send(bad); check('Add refuses ' + JSON.stringify(bad) + ': nothing typed', sent.length === 0, JSON.stringify(sent)); }
  console.log(fails ? `\nFAILED: ${fails}` : '\nALL PASS'); fs.rmSync(tmp, { recursive: true, force: true }); process.exit(fails ? 1 : 0);
})().catch(e => { console.error(e); process.exit(2); });
