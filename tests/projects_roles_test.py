#!/usr/bin/env python3
"""The project listing rule (19 Dec 2026): only registry entries with role `project` are projects; `helper` folders, worktree folders, junk `.git` and unregistered
folders are not. Fresh install (no registry file) and a damaged registry fall back to the hardened folder scan. Covers shipmiracle/projects.py (list_projects, names,
unlisted, candidates, inspect_repo), registry.py (helper role, register, sync NAME), the CLI (`projects --unlisted`, `registry set NAME role`, `registry sync NAME --role`),
the `shipm init` registry row (proposals) and the JS side (vscode-ext/shipmiracle-panel/listing.js gives the same answer on the same tree).
Run: python3 tests/projects_roles_test.py (owner-only writers: run through bin/test-all, which drops the chat variables)."""
import os as _o, sys as _s; _s.path.insert(0, _o.path.dirname(_o.path.abspath(__file__))); import shipmiracle_isolation; shipmiracle_isolation.apply_to_environ()   # test isolation: fresh HOME/SHIPMIRACLE_HOME/CONFIG/STATE unless already temp
import io, json, os, pathlib, shutil, subprocess, sys, tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["SHIPMIRACLE_TEST"] = "1"
from shipmiracle import UsageError, projects, registry  # noqa: E402
from shipmiracle.setup import rows  # noqa: E402

fails = 0
def check(name, ok, info=""):
    global fails
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else " :: " + str(info)))
    fails += 0 if ok else 1

TMP = pathlib.Path(tempfile.mkdtemp(prefix="shipmiracle-roles-")).resolve()
CFG = TMP / "cfg"; DEV = TMP / "dev"; STATE = TMP / "state"; WS = TMP / "ws"
for d in (DEV, STATE, WS):
    d.mkdir()
os.environ.update(SHIPMIRACLE_CONFIG=str(CFG), SHIPMIRACLE_STATE=str(STATE), SHIPMIRACLE_DEV=str(DEV), SHIPMIRACLE_WS=str(WS))
for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
    os.environ.pop(k, None)
GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")

def git(*a, cwd=None):
    r = subprocess.run(["git"] + list(a), cwd=cwd, env=GIT_ENV, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
    assert r.returncode == 0, (a, r.stdout)

def repo(name, origin=None):
    d = DEV / name
    git("init", "-q", "-b", "main", str(d))
    git("-C", str(d), "commit", "-q", "--allow-empty", "-m", "first")
    if origin:
        git("-C", str(d), "remote", "add", "origin", origin)
    return d

def shipm(*args):
    r = subprocess.run([str(ROOT / "bin" / "shipm")] + list(args), env=os.environ, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
    return r.returncode, r.stdout, r.stderr

# ---- the tree: what the owner's folder looks like, in small ----
alpha = repo("alpha", "git@github.com:octo/alpha.git")
shaj = repo("Orion", "git@github.com:octo/orion.git")
repo("Orion-calendar-src")                       # placeholder removed below: the worktree is made from Orion
shutil.rmtree(DEV / "Orion-calendar-src")
git("-C", str(shaj), "worktree", "add", "-q", str(DEV / "Orion-calendar"), "-b", "calendar")     # a worktree placed DIRECTLY in the projects folder
repo("sandbox", "git@github.com:octo/sandbox.git")  # a helper once it is registered as one
repo("loose", "git@github.com:octo/loose.git")      # a real repo nobody registered
repo("norem")                                      # real repo, no remote
repo("shipmiracle-staging", "git@github.com:octo/staging.git")
(DEV / "emptygit" / ".git").mkdir(parents=True)     # junk: an empty .git folder
(DEV / "junkfile").mkdir(); (DEV / "junkfile" / ".git").write_text("hello, not a pointer\n")
(DEV / "ghost").mkdir(); (DEV / "ghost" / ".git").write_text("gitdir: %s/nowhere/.git/worktrees/x\n" % TMP)
(DEV / ".dotrepo").mkdir(); (DEV / ".dotrepo" / ".git").mkdir()
(DEV / "ctl\x07name").mkdir(); git("init", "-q", str(DEV / "ctl\x07name"))

REAL = ["Orion", "alpha", "loose", "norem", "sandbox", "shipmiracle-staging"]       # real repos, sorted by code point; the worktree and the junk are not here

# 1. inspect_repo and the hardened scan
check("inspect: a repo, a worktree of Orion, junk (empty .git, text, nowhere)",
      projects.inspect_repo(str(DEV), "alpha") == ("repo", "") and projects.inspect_repo(str(DEV), "Orion-calendar") == ("worktree", "Orion")
      and projects.inspect_repo(str(DEV), "emptygit")[0] == "junk" and projects.inspect_repo(str(DEV), "junkfile")[0] == "junk" and projects.inspect_repo(str(DEV), "ghost")[0] == "junk",
      [projects.inspect_repo(str(DEV), n) for n in ("alpha", "Orion-calendar", "emptygit", "junkfile", "ghost")])
check("the worktree's .git is a FILE that points into Orion/.git/worktrees (the real shape of ~/Developer/Orion-calendar)",
      (DEV / "Orion-calendar" / ".git").is_file() and "/Orion/.git/worktrees/" in (DEV / "Orion-calendar" / ".git").read_text())

# 2. FRESH install: no registry file -> the hardened folder scan (real repos only), nothing hidden by a registry
check("fresh: no registry file", not registry.path().exists() and projects.listing_mode() == "fresh")
check("fresh: names() is every real repo, no worktree, no junk, no dot-name, no control-character name", projects.names(DEV) == REAL, projects.names(DEV))
check("fresh: list_projects agrees with names()", [p.name for p in projects.list_projects(DEV)] == REAL)
check("fresh: candidates() (what init may propose) is the same set", [p.name for p in projects.candidates(DEV)] == REAL)
check("fresh: unlisted() names the worktree and the junk, never a registry reason",
      {(u["name"], u["reason"]) for u in projects.unlisted(DEV)} == {("Orion-calendar", "worktree"), ("emptygit", "not-a-repo"), ("junkfile", "not-a-repo"), ("ghost", "not-a-repo")},
      projects.unlisted(DEV))
check("resolve()/get() keep the wide scan: a junk .git folder and the worktree folder still resolve (the gate needs them)",
      projects.get("emptygit", DEV) is not None and projects.resolve(str(DEV / "Orion-calendar" / "x"), DEV) is not None)

# 3. role validation
for good in ("project", "helper", "workspace"):
    registry._validate("role", good)
for bad in ("public-engine", "Helper", "", None, 5):
    try:
        registry._validate("role", bad); ok = False
    except UsageError:
        ok = True
    check("role %r is refused by `registry set`" % (bad,), ok)
check("helper is a known role; an absent role reads as project", registry.role_of({"role": "helper"}) == "helper" and registry.role_of({}) == "project" and registry.role_of({"role": "x"}) == "project")

# 4. registry rule: register some, leave others
by = {p.name: p for p in projects.candidates(DEV)}
registry.sync([by["alpha"], by["Orion"], by["norem"]], DEV)                         # three projects (the role is written: project)
registry.sync([by["sandbox"]], DEV, role="helper")
check("sync(role=helper) wrote role helper only for the folder it added", registry.entry(by["sandbox"].id)["role"] == "helper" and registry.entry(by["alpha"].id)["role"] == "project")
check("registry rule: names() is exactly the registered project-role repos", projects.names(DEV) == ["Orion", "alpha", "norem"], projects.names(DEV))
check("registry rule: list_projects == names()", [p.name for p in projects.list_projects(DEV)] == projects.names(DEV))
check("registry rule: a helper is not listed", "sandbox" not in projects.names(DEV))
check("registry rule: an unregistered real repo is not listed", "loose" not in projects.names(DEV) and "shipmiracle-staging" not in projects.names(DEV))
check("registry rule: the worktree folder is not listed (it is part of Orion)", "Orion-calendar" not in projects.names(DEV))
check("registry rule: junk .git folders are not listed", not {"emptygit", "junkfile", "ghost"} & set(projects.names(DEV)))
check("registry rule: listing_mode is registry", projects.listing_mode() == "registry")
U = {u["name"]: u for u in projects.unlisted(DEV)}
check("unlisted(): helper, worktree of Orion, not-registered, not-a-repo, each with its reason",
      U["sandbox"]["reason"] == "helper" and U["Orion-calendar"] == {"name": "Orion-calendar", "reason": "worktree", "detail": "Orion"}
      and U["loose"]["reason"] == "not-registered" and U["shipmiracle-staging"]["reason"] == "not-registered" and U["emptygit"]["reason"] == "not-a-repo"
      and "alpha" not in U and ".dotrepo" not in U, U)
check("get() still finds a helper and an unregistered repo (hooks, `shipm idea -p ideas`, registry set need them)", projects.get("sandbox", DEV) is not None and projects.get("loose", DEV) is not None)
check("resolve() still finds a path inside a helper", projects.resolve(str(DEV / "sandbox" / "a" / "b"), DEV) is not None)

# 5. a pre-existing entry without a role reads as project
rj = json.loads(registry.path().read_text())
del rj["projects"][by["alpha"].id]["role"]
registry.path().write_text(json.dumps(rj))
check("an entry with no role field is listed (reads as project)", "alpha" in projects.names(DEV))

# 6. a registered entry whose role was changed to helper disappears; back to project returns
registry.set_field(by["norem"].id, "role", "helper")
check("set role helper hides the project", "norem" not in projects.names(DEV))
registry.set_field(by["norem"].id, "role", "project")
check("set role project lists it again", "norem" in projects.names(DEV))

# 7. register(): adds a missing entry with the role, changes an existing one, refuses a worktree and junk
check("register(loose, helper) adds the entry", registry.register(by["loose"], "helper") == "added" and registry.entry(by["loose"].id)["role"] == "helper")
check("register(loose, project) changes it", registry.register(by["loose"], "project") == "changed" and "loose" in projects.names(DEV))
check("register(loose, project) again is a no-op", registry.register(by["loose"], "project") == "same")
wt = projects.get("Orion-calendar", DEV)
for p, what in ((wt, "the worktree"), (projects.get("emptygit", DEV), "an empty .git folder"), (projects.get("junkfile", DEV), "a junk .git file")):
    try:
        registry.register(p, "project"); ok = False
    except UsageError as e:
        ok = True
    check("register refuses %s" % what, ok and registry.entry(p.id) is None)
check("a worktree is never in propose() or sync() without a list", projects.get("Orion-calendar", DEV).id not in registry.propose(None, DEV)["projects"])

# 8. CLI
rc, out, err = shipm("projects", "--unlisted")
check("CLI `projects --unlisted` lists every unlisted folder with its reason", rc == 0 and "sandbox\thelper (not a project)" in out and "Orion-calendar\tworktree of Orion (part of that project)" in out
      and "shipmiracle-staging\tnot added yet: shipm registry set shipmiracle-staging role project" in out and "emptygit\tnot a real git repo" in out, (rc, out, err))
rc, out, err = shipm("projects")
check("CLI `projects` lists only the listed projects", rc == 0 and out.split() == ["Orion", "alpha", "loose", "norem"], (rc, out, err))
rc, out, err = shipm("projects", "--unlisted", "--json")
j = json.loads(out)
check("CLI `projects --unlisted --json` has mode and rows", rc == 0 and j["mode"] == "registry" and any(r["name"] == "sandbox" and r["reason"] == "helper" for r in j["unlisted"]), out[:300])
rc, out, err = shipm("registry", "set", "shipmiracle-staging", "role", "helper")
check("CLI `registry set NAME role helper` on a folder not in the registry adds it as a helper", rc == 0 and registry.entry(by["shipmiracle-staging"].id)["role"] == "helper", (rc, out, err))
check("... and it is then not listed and shown as helper in --unlisted", "shipmiracle-staging" not in projects.names(DEV) and {u["name"]: u["reason"] for u in projects.unlisted(DEV)}["shipmiracle-staging"] == "helper")
rc, out, err = shipm("registry", "set", "Orion-calendar", "role", "project")
check("CLI refuses to register the worktree folder, saying whose worktree it is", rc == 2 and "worktree of Orion" in err and registry.entry(wt.id) is None, (rc, out, err))
rc, out, err = shipm("registry", "set", "emptygit", "role", "project")
check("CLI refuses a junk .git folder", rc == 2 and "not a real git repo" in err, (rc, out, err))
rc, out, err = shipm("registry", "set", "alpha", "role", "nonsense")
check("CLI refuses an unknown role", rc == 2 and "expected project, helper or workspace" in err, (rc, out, err))
rc, out, err = shipm("registry", "set", "alpha", "role", "public-engine")
check("CLI refuses public-engine via set", rc == 2, (rc, out, err))

# 9. `registry sync NAME` adds ONLY that folder (bin/new-project)
n0 = len(registry.load()["projects"])
fresh = repo("brandnew", "git@github.com:octo/brandnew.git"); repo("bystander", "git@github.com:octo/bystander.git")
rc, out, err = shipm("registry", "sync", "brandnew")
ids = set(registry.load()["projects"])
check("registry sync NAME adds exactly one entry (not every unregistered folder), role project", rc == 0 and out.strip() == "added 1, filled 0" and len(ids) == n0 + 1
      and registry.entry(projects.project_id(fresh))["role"] == "project" and "norem" in projects.names(DEV) and projects.get("shipmiracle-staging", DEV) is not None, (rc, out, err))
check("registry sync NAME: another unregistered repo folder (bystander) stays unregistered", registry.entry(projects.project_id(DEV / "bystander")) is None and "bystander" not in projects.names(DEV))
repo("brandhelp")
rc, out, err = shipm("registry", "sync", "brandhelp", "--role", "helper")
check("registry sync NAME --role helper adds a helper (new-project --helper)", rc == 0 and registry.entry(projects.project_id(DEV / "brandhelp"))["role"] == "helper" and "brandhelp" not in projects.names(DEV), (rc, out, err))
rc, out, err = shipm("registry", "sync", "nope-nothing")
check("registry sync NAME of a missing folder is refused", rc == 3, (rc, out, err))
rc, out, err = shipm("registry", "sync", "Orion-calendar")
check("registry sync NAME of the worktree folder is refused", rc == 2 and "worktree of Orion" in err, (rc, out, err))
rc, out, err = shipm("registry", "sync", "a", "b")
check("registry sync with two names is refused", rc == 2, (rc, out, err))

# 10. bin/new-project passes ONLY the new folder (static: the call sites)
np = (ROOT / "bin" / "new-project").read_text()
check("bin/new-project calls `registry sync \"$name\" --role \"$role\"` and no bare `registry sync`", 'registry sync "$name" --role "$role"' in np and "registry sync >" not in np)
check("bin/new-project has --helper (role helper) and defaults to project", '--helper) role="helper"' in np and 'role="project"' in np)

# 11. engine checkout: hidden like before, even when it is a helper-less workspace entry or unregistered
eng = repo("AI-Workspace", "git@github.com:octo/ai-workspace.git"); (eng / "bin").mkdir(); (eng / "bin" / "shipm").write_text("x"); (eng / "shipmiracle").mkdir(); (eng / "shipmiracle" / "__init__.py").write_text("")
os.environ["SHIPMIRACLE_WS"] = str(eng)
check("engine checkout is hidden (unregistered)", "AI-Workspace" not in projects.names(DEV) and "AI-Workspace" not in [p.name for p in projects.list_projects(DEV)])
rc, out, err = shipm("registry", "set", "AI-Workspace", "role", "workspace")
check("registry set AI-Workspace role workspace works and the engine stays hidden", rc == 0 and "AI-Workspace" not in projects.names(DEV), (rc, out, err))
check("the engine is not reported as an unlisted folder", "AI-Workspace" not in {u["name"] for u in projects.unlisted(DEV)})
os.environ["SHIPMIRACLE_WS"] = str(WS)
check("a workspace-role folder that is NOT the engine is not listed", "AI-Workspace" not in projects.names(DEV))

# 12. the init row: proposals
add, skip, prop = rows.registry_plan()
names_add = sorted(prop["projects"][i]["name"] for i in add)
skip_d = dict(skip)
check("init row: adds only real repos with a remote that do not look like helpers", names_add == ["bystander"], names_add)
repo("pending-one", "git@github.com:octo/pending-one.git"); repo("backups-old", "git@github.com:octo/b.git"); repo("desk", "git@github.com:octo/d.git"); repo("test-repo", "git@github.com:octo/t.git"); repo("ci-template", "git@github.com:octo/c.git"); repo("tmp", "git@github.com:octo/m.git"); repo("pending-noremote")
add, skip, prop = rows.registry_plan()
names_add = sorted(prop["projects"][i]["name"] for i in add)
skip_d = dict(skip)
check("init row: proposes bystander and pending-one (real repo, remote, plain name) and nothing else", names_add == ["bystander", "pending-one"], names_add)
check("init row: helper-looking names are skipped with the reason (backups-old, desk, test-repo, ci-template, tmp)",
      all(skip_d.get(n) == "looks like a helper" for n in ("backups-old", "desk", "test-repo", "ci-template", "tmp")), skip_d)
check("init row: a folder without a remote is skipped, not added", skip_d.get("pending-noremote") == "no git remote", skip_d)
check("init row: worktree folder and junk .git are never proposed or even listed as skipped", not ({"Orion-calendar", "emptygit", "junkfile", "ghost"} & (set(skip_d) | set(names_add))), skip_d)
check("init row: already registered folders (any role) are not proposed again", not ({"alpha", "sandbox", "shipmiracle-staging", "brandnew", "loose"} & (set(skip_d) | set(names_add))))
st, msg = rows.probe_registry(None)
check("init probe: red, names the folder to add and prints the exact set line for every skipped one", st == "red" and "pending-one" in msg and "shipm registry set desk role project|helper" in msg, (st, msg))
check("looks_like_helper: names", [rows.looks_like_helper(n) for n in ("shipmiracle-staging", "orion-backups", "Desk", "test-repo", "sandbox", "tmp", "ci-template", "latest-news", "contest", "alpha")]
      == [True, True, True, True, True, True, True, False, False, False])
miss, prop2 = rows._missing_ids()
registry.write_missing({"v": 1, "projects": {i: prop2["projects"][i] for i in miss}})
st, msg = rows.probe_registry(None)
check("after the add, the probe is green and still lists what was left out (not a bulk add)", st == "green" and "not added" in msg and "pending-noremote" in msg and registry.entry(projects.project_id(DEV / "desk")) is None, (st, msg))
check("row text: no 'adds your existing projects' bulk promise left", "Adds your existing projects to the registry" not in (ROOT / "shipmiracle" / "setup" / "rows.py").read_text())

# 13. a damaged registry file -> the hardened scan, said once on stderr
good = registry.path().read_bytes()
registry.path().write_text("{ not json")
code = ("import sys; sys.path.insert(0, %r); from shipmiracle import projects; a = projects.names(%r); b = [p.name for p in projects.list_projects(%r)]; c = projects.listing_mode(); print(a == b, c, len(a))"
        % (str(ROOT), str(DEV), str(DEV)))
r = subprocess.run([sys.executable, "-c", code], env=os.environ, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
check("corrupt registry: names() is the hardened scan (real repos only), mode corrupt", r.returncode == 0 and r.stdout.split()[:2] == ["True", "corrupt"] and int(r.stdout.split()[2]) >= len(REAL), (r.stdout, r.stderr))
check("corrupt registry: said ONCE on stderr (three calls, one warning)", r.stderr.count("cannot be read") == 1 and "doctor" in r.stderr, r.stderr)
check("corrupt registry: junk, worktree and dot folders stay out of the fallback", "emptygit" not in projects.names(DEV) and "Orion-calendar" not in projects.names(DEV))
check("corrupt registry: --unlisted is empty of registry reasons", all(u["reason"] in ("worktree", "not-a-repo") for u in projects.unlisted(DEV)))
for bad in ('{"v": 2, "projects": {}}', '{"v": 1, "projects": []}', '{"v": 1, "projects": {"abc": 5}}', "[]", ""):
    registry.path().write_text(bad)
    check("corrupt registry shape %r falls back to the scan" % bad[:30], projects.listing_mode() == "corrupt" and "alpha" in projects.names(DEV))
registry.path().write_text('{"v": 1, "projects": {}}')
check("an EMPTY but valid registry lists nothing (the rule is on); everything is unlisted as not-registered", projects.names(DEV) == [] and projects.listing_mode() == "registry")
registry.path().write_bytes(good)
check("restored registry works again", "alpha" in projects.names(DEV) and "sandbox" not in projects.names(DEV))

# 14. JS parity: listing.js gives the same names and reasons on the same tree
if shutil.which("node") is None and sys.platform != "darwin":
    print("SKIP projects_roles_test JS parity: node is not installed here")
else:
    NODE = """process.env.SHIPMIRACLE_TEST='1'; const l = require(process.argv[1] + '/vscode-ext/shipmiracle-panel/listing.js').listing(process.argv[2]); console.log(JSON.stringify(l));"""
    def js():
        r = subprocess.run(["node", "-e", NODE, str(ROOT), str(DEV)], env=dict(os.environ, SHIPMIRACLE_EXT_DEV=str(DEV), SHIPMIRACLE_EXT_WS=str(os.environ["SHIPMIRACLE_WS"])), stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        return json.loads(r.stdout) if r.returncode == 0 else r.stderr[-300:]
    L = js()
    check("JS parity (registry mode): same names as projects.names()", isinstance(L, dict) and L["mode"] == "registry" and L["names"] == projects.names(DEV), (L, projects.names(DEV)))
    check("JS parity: same unlisted reasons (not-registered, helper, worktree, not-a-repo)", isinstance(L, dict) and {(u["name"], u["reason"]) for u in L["unlisted"]} == {(u["name"], u["reason"]) for u in projects.unlisted(DEV)},
          (L["unlisted"] if isinstance(L, dict) else L, projects.unlisted(DEV)))
    registry.path().write_text("{ not json")
    L = js()
    check("JS parity: a damaged registry -> mode corrupt and the hardened scan", isinstance(L, dict) and L["mode"] == "corrupt" and L["names"] == projects.names(DEV) and "emptygit" not in L["names"], L)
    registry.path().write_bytes(good)
    cfgbak = CFG.with_name("cfg-moved"); CFG.rename(cfgbak)
    L = js()
    check("JS parity: no registry file -> mode fresh and the hardened scan", isinstance(L, dict) and L["mode"] == "fresh" and L["names"] == projects.names(DEV) and "Orion-calendar" not in L["names"], L)
    cfgbak.rename(CFG)

# 14b. the Ideas inbox is a helper (the owner's shape), yet `idea index` still lists its own idea and `idea -p ideas list` works
repo("ideas")
registry.register(projects.get("ideas", DEV), "helper")
def idea(*args):
    r = subprocess.run([str(ROOT / "bin" / "idea")] + list(args), env=dict(os.environ, SHIPMIRACLE_HOME=str(TMP / "home")), stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
    return r.returncode, r.stdout, r.stderr
(TMP / "home").mkdir(exist_ok=True)
rc, out, err = idea("-p", "ideas", "add", "inbox-idea-zebra #inbox")
check("idea: the Ideas inbox (a helper) accepts an idea", rc == 0, (rc, out, err))
check("idea: ideas is a helper, so not in projects.names()", "ideas" not in projects.names(DEV))
rc, out, err = idea("index")
check("idea index: still lists the Inbox's own idea when ideas is a helper", rc == 0 and "inbox-idea-zebra" in out and any(l.startswith("ideas ") for l in out.splitlines()), (rc, out, err))
rc, out, err = idea("-p", "ideas", "list")
check("idea -p ideas list: still works for the helper inbox", rc == 0 and "inbox-idea-zebra" in out, (rc, out, err))

# 15. the owner step script: dry run by default, --run needs the typed word, exactly three registry sets
LOG = TMP / "stub.log"; STUB = TMP / "stub-shipm"
STUB.write_text('#!/bin/bash\necho "$@" >> "%s"\n' % LOG); STUB.chmod(0o755)
SCRIPT = ROOT / "docs" / "owner-steps" / "projects-roles.sh"
def step(args, stdin=""):
    LOG.write_text("")
    r = subprocess.run(["bash", str(SCRIPT)] + args, input=stdin, env=dict(os.environ, PROJROLES_SHIPM=str(STUB)), stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
    return r.returncode, r.stdout, LOG.read_text().splitlines()
if SCRIPT.exists():      # docs/owner-steps/** is lab-only: skipped in the public tree
    rc, out, calls = step([])
    check("owner step: dry run prints the three commands and runs nothing", rc == 0 and calls == [] and "registry set sandbox role helper" in out and "registry set ideas role helper" in out and "registry set AI-Workspace role workspace" in out, (rc, out, calls))
    rc, out, calls = step(["--run"], "yes\n")
    check("owner step: --run without the typed word runs nothing", rc == 1 and calls == [], (rc, out, calls))
    rc, out, calls = step(["--run"], "roles\n")
    check("owner step: --run with the word makes exactly the three sets, nothing else", rc == 0 and calls == ["registry set sandbox role helper", "registry set ideas role helper", "registry set AI-Workspace role workspace"], (rc, out, calls))
    LOG.write_text("")
    r = subprocess.run(["bash", str(SCRIPT)], env=dict(os.environ, CLAUDECODE="1", SHIPMIRACLE_TEST="0", PROJROLES_SHIPM=str(STUB)), stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
    check("owner step: refuses inside a Claude chat", r.returncode == 1 and "BLOCKED" in r.stderr and LOG.read_text() == "", (r.returncode, r.stderr))


shutil.rmtree(TMP, ignore_errors=True)
print("\nFAILED: %d" % fails if fails else "\nALL PASS"); sys.exit(1 if fails else 0)
