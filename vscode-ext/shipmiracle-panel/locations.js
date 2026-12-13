// Where things live: the projects folder, the Shipmiracle engine checkout, the registry. Shared by data.js and extension.js (tests replace ./data, not this file).
const fs = require('fs');
const os = require('os');
const path = require('path');

const HOME = os.homedir();
const testEnv = k => process.env.SHIPMIRACLE_TEST === '1' ? process.env[k] : undefined;     // test-only overrides (SHIPMIRACLE_EXT_*, SHIPMIRACLE_CONFIG) are read only when SHIPMIRACLE_TEST=1
// Folders come from the shipm config (~/.config/shipmiracle/config.json): paths.projects_dir (default ~/Developer) and engine.dir (the Shipmiracle engine checkout;
// default ~/Developer/shipmiracle, the clone folder of the public install). SHIPMIRACLE_CONFIG (the config folder) is read only when SHIPMIRACLE_TEST=1.
const CONFIG_DIR = testEnv('SHIPMIRACLE_CONFIG') || path.join(HOME, '.config', 'shipmiracle');
const jsonOrNull = f => require('./reports').readJson(f);
const cfgPath = key => {
  const c = jsonOrNull(path.join(CONFIG_DIR, 'config.json')); let v = c && typeof c === 'object' ? c[key] : null;
  if (typeof v === 'string' && v.startsWith('~/')) v = path.join(HOME, v.slice(2));
  return typeof v === 'string' && path.isAbsolute(v) ? v : null;
};
const DEV = testEnv('SHIPMIRACLE_EXT_DEV') || cfgPath('paths.projects_dir') || path.join(HOME, 'Developer');
const WS = testEnv('SHIPMIRACLE_EXT_WS') || cfgPath('engine.dir') || path.join(DEV, 'shipmiracle');
const realOr = p => { try { return fs.realpathSync(p); } catch (e) { return path.resolve(p); } };
const isHub = dir => realOr(dir) === realOr(WS);        // the hub is the engine checkout itself, not a project with a certain name
// A project the registry marks protected (or the engine itself) cannot be deleted from the panel (the delete tool checks again).
function isProtected(name, dir) {
  if (dir && isHub(dir)) return true;
  const r = jsonOrNull(path.join(CONFIG_DIR, 'registry.json')); const ps = r && r.projects && typeof r.projects === 'object' ? r.projects : {};
  return Object.values(ps).some(e => e && e.name === name && (e.protected === true || e.role === 'workspace' || e.role === 'public-engine'));
}

// The engine checkout is the tool, not one of the user's projects, so the project list leaves it out (same rule as shipmiracle/projects.py engine_keys / show_engine):
// engine folders = config engine.dir, the panel's WS test override, this extension's own folder two levels up when it is an engine checkout, and <dev>/shipmiracle when it
// looks like one (shipmiracle/__init__.py and bin/shipm). Config `projects.show_engine: true` (shipm config set projects.show_engine true) lists it like any project.
// Read on every call (a cheap capped read of config.json), so the setting takes effect at the next refresh.
const looksLikeEngine = d => { try { return fs.statSync(path.join(d, 'shipmiracle', '__init__.py')).isFile() && fs.statSync(path.join(d, 'bin', 'shipm')).isFile(); } catch (e) { return false; } };
const showEngine = () => { const c = jsonOrNull(path.join(CONFIG_DIR, 'config.json')); return !!c && typeof c === 'object' && c['projects.show_engine'] === true; };
function engineDirs(dev) {
  const own = path.resolve(__dirname, '..', '..');
  const c = [cfgPath('engine.dir'), testEnv('SHIPMIRACLE_EXT_WS'), looksLikeEngine(own) ? own : null, looksLikeEngine(path.join(dev, 'shipmiracle')) ? path.join(dev, 'shipmiracle') : null];
  return c.filter(Boolean).map(realOr);
}

module.exports = { CONFIG_DIR, DEV, WS, isHub, isProtected, engineDirs, showEngine };
