// Which folders under the projects folder are project cards. The same rule as shipmiracle/projects.py (list_projects / names / unlisted), in JS.
// A CANDIDATE is a direct child of dev, not dot-named, no control character in the name, that is a real repo: `.git` is a folder with a HEAD file, or a file with
// a valid `gitdir:` pointer; a `.git` file pointing into <other child>/.git/worktrees/... is a worktree of that project (part of it, never a card of its own).
// A LISTED project is a candidate with an entry in <config>/registry.json whose role is `project` (a missing role reads as project). Safety net: no registry file
// (fresh install) or an unreadable / oversize / malformed one -> every candidate is listed (mode 'fresh' / 'corrupt'; the panel says so once).
// Read-only. The registry is read like the other state files (reports.readCapped: size cap, no symlink, no FIFO). One name per folder, the engine checkout hidden, as before.
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const { CONFIG_DIR, engineDirs, showEngine } = require('./locations');
const { readCapped } = require('./reports');

const MAX_REGISTRY = 4 << 20;                                   // the engine's registry stays far below this (about 1 KB per project)
const ROLES = ['project', 'helper', 'workspace', 'public-engine'];
const IS_WSL = process.platform === 'linux' && /microsoft/i.test(require('os').release());
const foldPath = p => (process.platform === 'darwin' || (IS_WSL && /^\/mnt\/[A-Za-z](\/|$)/.test(p))) ? p.normalize('NFC').toLowerCase() : p;
const unsafeName = n => /\p{C}/u.test(n);                       // Python unicodedata.category(c).startswith("C"): control, format, surrogate, private use, unassigned
const realOr = p => { try { return fs.realpathSync(p); } catch (e) { return path.resolve(p); } };
const projectId = real => crypto.createHash('sha256').update('shipmiracle-project:' + real).digest('hex').slice(0, 12);
const isDir = p => { try { return fs.statSync(p).isDirectory(); } catch (e) { return false; } };
const isFile = p => { try { return fs.statSync(p).isFile(); } catch (e) { return false; } };

// -> { kind: 'repo' } | { kind: 'worktree', of: <parent name> } | { kind: 'junk', why }   (same answers as projects.inspect_repo)
function inspectRepo(dev, name) {
  const base = path.join(dev, name), g = path.join(base, '.git');
  if (isDir(g)) return isFile(path.join(g, 'HEAD')) ? { kind: 'repo' } : { kind: 'junk', why: 'the .git folder has no HEAD' };
  if (!isFile(g)) return { kind: 'junk', why: 'no .git' };
  let first = '';
  try { const r = readCapped(g, 1 << 16, true); if (!r.ok) return { kind: 'junk', why: 'the .git file cannot be read' }; first = r.text.split(/\r\n|\r|\n/)[0] || ''; } catch (e) { return { kind: 'junk', why: 'the .git file cannot be read' }; }
  const m = /^gitdir:\s*(.+?)\s*$/.exec(first);
  if (!m || m[1].includes('\0')) return { kind: 'junk', why: 'the .git file is not a gitdir pointer' };
  let target = m[1]; if (!path.isAbsolute(target)) target = path.join(base, target);
  target = realOr(target);
  if (!isFile(path.join(target, 'HEAD'))) return { kind: 'junk', why: 'the gitdir pointer leads nowhere' };
  const wm = /^(.+)\/\.git\/worktrees\/[^/]+$/.exec(target);
  if (wm && path.dirname(wm[1]) === realOr(dev) && realOr(base) !== wm[1]) return { kind: 'worktree', of: path.basename(wm[1]) };
  return { kind: 'repo' };
}

// -> { mode: 'registry', roles: Map(id -> role) } | { mode: 'fresh' } | { mode: 'corrupt' }
function readRegistry() {
  const f = path.join(CONFIG_DIR, 'registry.json');
  try { fs.lstatSync(f); } catch (e) { return e && e.code === 'ENOENT' ? { mode: 'fresh' } : { mode: 'corrupt' }; }
  const r = readCapped(f, MAX_REGISTRY, false); if (!r.ok) return { mode: 'corrupt' };
  let j; try { j = JSON.parse(r.text); } catch (e) { return { mode: 'corrupt' }; }
  if (!j || typeof j !== 'object' || Array.isArray(j) || j.v !== 1 || !j.projects || typeof j.projects !== 'object' || Array.isArray(j.projects)) return { mode: 'corrupt' };
  const roles = new Map();
  for (const [id, e] of Object.entries(j.projects)) {
    if (!e || typeof e !== 'object' || Array.isArray(e)) return { mode: 'corrupt' };
    roles.set(id, ROLES.includes(e.role) ? e.role : 'project');
  }
  return { mode: 'registry', roles };
}

// -> { names: [project names], mode, unlisted: [{name, reason, detail}], inbox: ['ideas']|[] }
// inbox: the `ideas` folder when it is a registered HELPER and a real repo: the panel still reads it for the Inbox line and the ask inbox (it is never a card).
function listing(dev) {
  let entries; try { entries = fs.readdirSync(dev).filter(n => !n.startsWith('.') && !unsafeName(n) && fs.existsSync(path.join(dev, n, '.git'))).sort(); } catch (e) { return { names: [], mode: 'fresh', unlisted: [], inbox: [] }; }
  const hide = showEngine() ? new Set() : new Set(engineDirs(dev).map(foldPath));
  const eng = new Set(engineDirs(dev).map(foldPath));
  const reg = readRegistry();
  const kept = new Map(), unlisted = []; let inbox = [];
  for (const n of entries) {
    const info = inspectRepo(dev, n);
    if (info.kind === 'worktree') { unlisted.push({ name: n, reason: 'worktree', detail: info.of }); continue; }
    if (info.kind !== 'repo') { unlisted.push({ name: n, reason: 'not-a-repo', detail: info.why }); continue; }
    const dir = path.join(dev, n); let real = dir, link = false;
    try { real = fs.realpathSync(dir); link = fs.lstatSync(dir).isSymbolicLink(); } catch (e) { /* unreadable: keep it under its own path */ }
    const key = foldPath(real), role = reg.mode === 'registry' ? reg.roles.get(projectId(real)) : undefined;
    if (reg.mode === 'registry') {
      const isEng = eng.has(key);
      if (!(role === 'project' || (isEng && (role === undefined || role === 'workspace')))) {
        if (isEng) continue;
        if (role === 'helper' && n === 'ideas') inbox = ['ideas'];
        unlisted.push({ name: n, reason: role === undefined ? 'not-registered' : role, detail: '' }); continue;
      }
    }
    if (hide.has(key)) continue;
    const old = kept.get(key);
    if (!old || (old.link && !link)) kept.set(key, { n, link });
  }
  return { names: [...kept.values()].map(x => x.n).sort(), mode: reg.mode, unlisted: unlisted.sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0)), inbox };
}

module.exports = { listing, inspectRepo, readRegistry, projectId, unsafeName };
