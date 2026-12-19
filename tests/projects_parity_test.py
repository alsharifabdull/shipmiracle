#!/usr/bin/env python3
"""Project list parity: the panel's real data.js listProjectNames (run by node), the old bin/idea and bin/shipm-watch expression
(copied verbatim below) and shipmiracle.projects.names on the same fixture trees. The narrowings are asserted explicitly.
Run: python3 tests/projects_parity_test.py"""
import os as _o, sys as _s; _s.path.insert(0, _o.path.dirname(_o.path.abspath(__file__))); import shipmiracle_isolation; shipmiracle_isolation.apply_to_environ()   # test isolation: fresh HOME/SHIPMIRACLE_HOME/CONFIG/STATE unless already temp
import json, os, pathlib, shutil, subprocess, sys, tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["SHIPMIRACLE_TEST"] = "1"
from shipmiracle import projects  # noqa: E402
if shutil.which("node") is None and sys.platform != "darwin":
    print("SKIP projects_parity_test: node is not installed here (the Linux container image is python-only by design); the panel side of the parity runs on the Mac and in CI")
    sys.exit(0)

fails = 0
def check(name, ok, info=""):
    global fails
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else " :: " + str(info)))
    fails += 0 if ok else 1

# --- fixtures copied verbatim from the old code ---
def old_idea(DEV):          # bin/idea:241
    names = sorted(p.name for p in DEV.iterdir() if (p / ".git").exists())
    return names
def old_idea_guarded(DEV):  # bin/idea:301
    return sorted(p.name for p in DEV.iterdir() if (p / ".git").exists()) if DEV.exists() else []
def old_watch(DEV):         # bin/shipm-watch:226 (inside projects())
    try:
        return sorted(p.name for p in DEV.iterdir() if (p / ".git").exists())
    except Exception:
        return []

NODE = """
const path = require('path'); process.env.SHIPMIRACLE_TEST='1'; process.env.SHIPMIRACLE_EXT_STATE=process.argv[2]+'/state'; process.env.SHIPMIRACLE_EXT_DEV=process.argv[1]; process.env.SHIPMIRACLE_EXT_WS=process.argv[4]||process.argv[2]+'/ws';
const d = require(path.join(process.argv[3], 'vscode-ext/shipmiracle-panel/data.js'));
console.log(JSON.stringify(d.listProjectNames(process.argv[1])));
"""
def node_names(dev, scratch, ws=None):
    r = subprocess.run(["node", "-e", NODE, str(dev), str(scratch), str(ROOT)] + ([str(ws)] if ws else []), stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
    if r.returncode != 0:
        return "node failed: " + r.stderr[-300:]
    return json.loads(r.stdout)

TMP = pathlib.Path(tempfile.mkdtemp(prefix="shipmiracle-par-"))
def mk(i, fn):
    base = TMP / ("c%d" % i); dev = base / "dev"; dev.mkdir(parents=True); fn(dev, base); return dev, base

def f_basic(dev, base):
    for n in ("alpha", "Beta", "zeta", "ünï"):
        shipmiracle_isolation.mkgit(dev / n / ".git")
    (dev / "plainfile").write_text("x")
    (dev / "nogit").mkdir()
def f_dot(dev, base):                       # narrowing 1: dot-named with .git
    shipmiracle_isolation.mkgit(dev / "a" / ".git"); shipmiracle_isolation.mkgit(dev / ".dot" / ".git"); (dev / ".worktrees" / "a").mkdir(parents=True)
def f_nongit(dev, base):                    # narrowing 2: non-git folder with the workspace files (only sync-tools loop 1 took it)
    (dev / "x").mkdir(); (dev / "x" / "AGENTS.md").write_text("a"); (dev / "x" / ".claude").mkdir(); (dev / "x" / "docs").mkdir(); (dev / "x" / "docs" / "STATUS.md").write_text("s")
    shipmiracle_isolation.mkgit(dev / "g" / ".git")
def f_link(dev, base):                      # symlink to a repo outside, broken symlink, .git file
    shipmiracle_isolation.mkgit(base / "ext" / ".git"); os.symlink(base / "ext", dev / "lnk"); os.symlink(base / "gone", dev / "broken")
    shipmiracle_isolation.mkgit(base / "gd"); (dev / "gf").mkdir(); (dev / "gf" / ".git").write_text("gitdir: %s\n" % (base / "gd"))
    (dev / "brokengit").mkdir(); os.symlink(base / "nowhere", dev / "brokengit" / ".git")
def f_empty(dev, base): pass
def f_many(dev, base):
    for i in range(40):
        shipmiracle_isolation.mkgit(dev / ("p%02d" % i) / ".git")
    for n in ("B", "a", "_u", "-d", "A b"):
        shipmiracle_isolation.mkgit(dev / n / ".git")

for i, (label, fn) in enumerate([("basic", f_basic), ("dot-named", f_dot), ("non-git", f_nongit), ("links", f_link), ("empty", f_empty), ("many", f_many)]):
    dev, base = mk(i, fn)
    new = projects.names(dev)
    nodes = node_names(dev, base)
    check("%s: panel (node data.js) list == Shipmiracle names" % label, isinstance(nodes, list) and sorted(nodes) == new, (nodes, new))
    nodot = [n for n in old_idea(dev) if not n.startswith(".")]
    check("%s: old bin/idea expression == Shipmiracle names (for every non-dot name)" % label, nodot == new, (nodot, new))
    check("%s: old bin/shipm-watch expression == bin/idea expression" % label, old_watch(dev) == old_idea(dev) == old_idea_guarded(dev))
    check("%s: Shipmiracle names == list_projects names" % label, new == [p.name for p in projects.list_projects(dev)])

# narrowings, explicit
dev = TMP / "c1" / "dev"
check("narrowing: old idea/watch listed the dot-named folder with .git, Shipmiracle and the panel never did",
      ".dot" in old_idea(dev) and ".dot" not in projects.names(dev) and ".dot" not in node_names(dev, TMP / "c1"))
dev = TMP / "c2" / "dev"
check("narrowing: a non-git folder with AGENTS.md/.claude/STATUS is not a project for anyone here (only sync-tools loop 1 looked at it)",
      projects.names(dev) == ["g"] and old_idea(dev) == ["g"] and node_names(dev, TMP / "c2") == ["g"])
dev = TMP / "c3" / "dev"
check("links: symlinked repo and .git file are listed; broken symlinks and a broken .git link are not",
      projects.names(dev) == ["gf", "lnk"], projects.names(dev))
# alias: a second name (symlink) for a folder that is already listed is one project in the panel, in names() and in list_projects
(TMP / "c3x").mkdir(); dev = TMP / "c3x" / "dev"; shipmiracle_isolation.mkgit(dev / "ALJUF-Deploy" / ".git"); os.symlink(dev / "ALJUF-Deploy", dev / "aljuf_deploy"); shipmiracle_isolation.mkgit(dev / "other" / ".git")
check("alias: the panel (node data.js), names() and list_projects all list ALJUF-Deploy once and keep the real folder",
      sorted(node_names(dev, TMP / "c3x")) == projects.names(dev) == [p.name for p in projects.list_projects(dev)] == ["ALJUF-Deploy", "other"], (node_names(dev, TMP / "c3x"), projects.names(dev)))
check("missing folder: all of them give an empty list",
      projects.names(TMP / "nope") == [] and old_watch(TMP / "nope") == [] and old_idea_guarded(TMP / "nope") == [] and node_names(TMP / "nope", TMP) == [])

# --- the engine clone is the tool, not a project: hidden by both sides unless projects.show_engine is on ---
def _engine_files(d):           # what the engine checkout looks like (shipmiracle/__init__.py + bin/shipm)
    (d / "shipmiracle").mkdir(parents=True); (d / "shipmiracle" / "__init__.py").write_text(""); (d / "bin").mkdir(); (d / "bin" / "shipm").write_text("x")
def _cfg(base, **kv):
    cd = base / "cfg"; cd.mkdir(exist_ok=True); (cd / "config.json").write_text(json.dumps(kv)); return cd
def _both(dev, base, cfg=None, ws=None):
    """(names(), node list) with SHIPMIRACLE_CONFIG = cfg (a folder without config.json when None) and the workspace = ws (both sides)."""
    old = {k: os.environ.get(k) for k in ("SHIPMIRACLE_CONFIG", "SHIPMIRACLE_WS")}
    os.environ["SHIPMIRACLE_CONFIG"] = str(cfg or (base / "nocfg"))
    if ws: os.environ["SHIPMIRACLE_WS"] = str(ws)
    else: os.environ.pop("SHIPMIRACLE_WS", None)
    try:
        return projects.names(dev), node_names(dev, base, ws), [p.name for p in projects.list_projects(dev, ws)]
    finally:
        for k, v in old.items():
            if v is None: os.environ.pop(k, None)
            else: os.environ[k] = v
def mk_eng(label, fn):
    base = TMP / label; dev = base / "dev"; dev.mkdir(parents=True); fn(dev, base); return dev, base

def e_default(dev, base):       # the public install: the clone ~/Developer/shipmiracle is a child of the projects folder
    shipmiracle_isolation.mkgit(dev / "shipmiracle" / ".git"); _engine_files(dev / "shipmiracle")
    shipmiracle_isolation.mkgit(dev / "mine" / ".git")
dev, base = mk_eng("e1", e_default)
a, b, c = _both(dev, base)
check("engine: ~/Developer/shipmiracle (looks like the engine) is hidden by names(), list_projects and the panel", a == ["mine"] and sorted(b) == a and c == a, (a, b, c))
a, b, c = _both(dev, base, _cfg(base, **{"projects.show_engine": True}))
check("engine: projects.show_engine=true lists it on both sides", a == ["mine", "shipmiracle"] and sorted(b) == a and c == a, (a, b, c))
a, b, c = _both(dev, base, _cfg(base, **{"projects.show_engine": False}))
check("engine: projects.show_engine=false hides it on both sides", a == ["mine"] and sorted(b) == a, (a, b))

def e_user_named(dev, base):    # a user's own project called shipmiracle that is NOT the engine stays a card
    shipmiracle_isolation.mkgit(dev / "shipmiracle" / ".git"); shipmiracle_isolation.mkgit(dev / "other" / ".git")
dev, base = mk_eng("e2", e_user_named)
a, b, c = _both(dev, base)
check("engine: a folder called shipmiracle that is not the engine is still a project", a == ["other", "shipmiracle"] and sorted(b) == a, (a, b))

def e_cfg(dev, base):           # engine.dir in the config names any folder; a symlink alias of it is the same folder; a 'workspace'-role project elsewhere stays
    shipmiracle_isolation.mkgit(dev / "eng" / ".git"); os.symlink(dev / "eng", dev / "eng-link"); shipmiracle_isolation.mkgit(dev / "mine-ws" / ".git")
dev, base = mk_eng("e3", e_cfg)
a, b, c = _both(dev, base, _cfg(base, **{"engine.dir": str(dev / "eng")}))
check("engine: config engine.dir hides that folder and its symlink alias; another folder stays", a == ["mine-ws"] and sorted(b) == a and c == a, (a, b, c))
a, b, c = _both(dev, base, _cfg(base, **{"engine.dir": str(dev / "eng-link")}))
check("engine: engine.dir given as the symlink hides the real folder too (realpath)", a == ["mine-ws"] and sorted(b) == a, (a, b))
a, b, c = _both(dev, base, _cfg(base, **{"engine.dir": str(dev / "eng"), "projects.show_engine": True}))
check("engine: show_engine=true shows the folder and (as before) its alias is not a second card", a == ["eng", "mine-ws"] and sorted(b) == a, (a, b))

def e_ws(dev, base):            # the Python workspace (SHIPMIRACLE_WS) / the panel's SHIPMIRACLE_EXT_WS
    shipmiracle_isolation.mkgit(dev / "wsfolder" / ".git"); shipmiracle_isolation.mkgit(dev / "p" / ".git")
dev, base = mk_eng("e4", e_ws)
a, b, c = _both(dev, base, ws=dev / "wsfolder")
check("engine: the running workspace folder is hidden on both sides", a == ["p"] and sorted(b) == a and c == a, (a, b, c))
os.environ["SHIPMIRACLE_WS"] = str(dev / "wsfolder")
check("engine: resolve() and get() still find the hidden engine folder (the gate and hooks need it)",
      projects.resolve(str(dev / "wsfolder"), dev) is not None and projects.get("wsfolder", dev) is not None and "wsfolder" not in projects.names(dev))
os.environ.pop("SHIPMIRACLE_WS", None)

# the live-tree equality is covered by projects_live_test.py
shutil.rmtree(TMP, ignore_errors=True)
print("\nFAILED: %d" % fails if fails else "\nALL PASS"); sys.exit(1 if fails else 0)
