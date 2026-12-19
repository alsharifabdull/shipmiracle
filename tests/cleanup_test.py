#!/usr/bin/env python3
"""`shipm cleanup` (0.1.4): the only tool that DELETES. Every refusal and skip has a real assertion: a tree fingerprint before and after wherever deletion must NOT happen.
Everything runs in temp folders (tests/shipmiracle_isolation.py); git is the real git on throw-away repos; lsof, ps, docker and xcrun are shims written into a temp bin folder that
is first on PATH (they read SHIPMIRACLE_FAKE_* switches, which run_tool passes through under SHIPMIRACLE_TEST=1). No lab-only file is used.
Run: python3 tests/cleanup_test.py"""
import hashlib, json, os, pathlib, plistlib, shutil, stat, subprocess, sys, time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
import shipmiracle_isolation as ISO  # noqa: E402

ENV, TMP = ISO.isolated_env(ws=None)
TMP = pathlib.Path(os.path.realpath(TMP))
H, C, S, DEV = TMP / "h", TMP / "c", TMP / "s", TMP / "dev"
FAKE = TMP / "fakebin"; FAKE.mkdir()
LOGD = TMP / "log"; LOGD.mkdir()
ORIG_PATH = os.environ["PATH"]
ENV["PATH"] = str(FAKE) + ":" + os.environ["PATH"]
ENV.update(SHIPMIRACLE_CLEANUP_HOST="idle", SHIPMIRACLE_FAKE_LOG=str(LOGD / "tools.log"), SHIPMIRACLE_FAKE_LSOF=str(LOGD / "lsof.txt"), SHIPMIRACLE_FAKE_PS=str(LOGD / "ps.txt"),
           SHIPMIRACLE_FAKE_SIMJSON=str(LOGD / "sim.json"), GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")
for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
    ENV.pop(k, None)
# Ages use max(mtime, ctime) and a ctime cannot be back-dated, so the scan clock (a test seam) is moved 30 days ahead: every fixture is then "30 days old" and a file made
# "just before the scan" gets an mtime one day before that clock.
NOW0 = time.time()
SCAN_NOW = NOW0 + 30 * 86400
ENV["SHIPMIRACLE_CLEANUP_SCAN_NOW"] = repr(SCAN_NOW)
os.environ.update(ENV)
from shipmiracle import cleanup, projects, config, paths  # noqa: E402

OLDDATE = "2026-11-01T10:00:00"
passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1; print("PASS", name)
    else:
        failed += 1; print("FAIL", name, str(detail)[:600])


def setf(**kw):
    """Switch a SHIPMIRACLE_FAKE_* / host seam in this process AND for every child (None removes it)."""
    for k, v in kw.items():
        if v is None:
            ENV.pop(k, None); os.environ.pop(k, None)
        else:
            ENV[k] = os.environ[k] = str(v)


def sh(argv, cwd=None, ok=True):
    r = subprocess.run(argv, cwd=cwd, env=ENV, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if ok and r.returncode != 0:
        raise SystemExit("setup failed: %s\n%s" % (argv, r.stderr.decode()))
    return r


def git(p, *a, date=None, ok=True):
    env = dict(ENV)
    if date:
        env.update(GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
    r = subprocess.run(["git", "-C", str(p)] + list(a), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if ok and r.returncode != 0:
        raise SystemExit("git failed: %s\n%s" % (a, r.stderr.decode()))
    return r


def old(path, days=30):
    t = time.time() - days * 86400
    for dp, dns, fns in os.walk(str(path), followlinks=False):
        for n in dns + fns:
            try:
                os.utime(os.path.join(dp, n), (t, t), follow_symlinks=False)
            except OSError:
                pass
    os.utime(str(path), (t, t), follow_symlinks=False)


def fresh(path, ago=86400):
    """Make `path` (and everything under it) look touched `ago` seconds before the scan clock (a future mtime: the ctime cannot be moved)."""
    t = SCAN_NOW - ago
    for dp, dns, fns in os.walk(str(path), followlinks=False):
        for n in dns + fns:
            os.utime(os.path.join(dp, n), (t, t), follow_symlinks=False)
    os.utime(str(path), (t, t), follow_symlinks=False)


def fingerprint(root):
    h = hashlib.sha256()
    for dp, dns, fns in os.walk(str(root), followlinks=False):
        dns.sort()
        for n in sorted(dns + fns):
            p = os.path.join(dp, n); st = os.lstat(p)
            h.update(("%s|%o|%d|%d|%s\n" % (os.path.relpath(p, str(root)), st.st_mode, st.st_size, st.st_mtime_ns, os.readlink(p) if os.path.islink(p) else "")).encode("utf-8", "surrogateescape"))
            if stat.S_ISREG(st.st_mode):
                h.update(open(p, "rb").read())
    return h.hexdigest()


def shim(name, body):
    p = FAKE / name
    p.write_text("#!/bin/sh\n" + body)
    p.chmod(0o755)


def tools_log():
    p = LOGD / "tools.log"
    return p.read_text() if p.exists() else ""


def clear_log():
    (LOGD / "tools.log").write_text("")


def shipm(*args, env=None, timeout=120):
    r = subprocess.run([sys.executable, str(ROOT / "bin" / "shipm")] + list(args), env=env or ENV, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=str(TMP), timeout=timeout)
    return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")


def register(*entries):
    """Overwrite the registry: entries are (path, role) or a path (role project)."""
    reg = {}
    for e in entries:
        p, role = (e, "project") if not isinstance(e, tuple) else e
        reg[projects.project_id(p)] = {"role": role}
    C.mkdir(exist_ok=True)
    (C / "registry.json").write_text(json.dumps({"v": 1, "projects": reg}))


def mkproj(name, dirs=("build",), marker="package.json", ignore="build/\ndist/\n.next/\ncoverage/\n__pycache__/\n.gradle/\nnode_modules/\n.venv/\nPods/\n", age=30, extra=None, base=None):
    """A git project under DEV with ignored, old build folders (each with one file)."""
    P = (base or DEV) / name
    P.mkdir(parents=True)
    git(P, "init", "-q", "-b", "main")
    if marker:
        (P / marker).write_text("{}")
    (P / ".gitignore").write_text(ignore)
    git(P, "add", "."); git(P, "commit", "-q", "-m", "init", date=OLDDATE)
    for d in dirs:
        (P / d).mkdir(); (P / d / "o.bin").write_text("x" * 3000)
        if age is not None:
            old(P / d, age)
    if extra:
        extra(P)
    return P


def scan(classes=("build",), now=None):
    ctx = cleanup.Context(now=now)
    return ctx, cleanup.scan(ctx, classes)


def paths_of(plan, cls=None):
    return [i["path"] for i in plan["items"] if cls is None or i["cls"] == cls]


def skipped_has(plan, text):
    return any(text in k for k in plan["skipped"])


def run_in(P_list, classes=("build",), delete=True, note=None):
    register(*P_list)
    return cleanup.run_once(delete, False, classes=classes, note=note)


def crafted(parent, name, roots):
    """A hand-made plan item (what the scan would have produced), for refusals that need a path the scan itself would never reach."""
    pst = os.stat(str(parent))
    try:
        st = os.stat(os.path.join(str(parent), name), follow_symlinks=False); ino, dev = st.st_ino, st.st_dev
    except OSError:
        ino, dev = 0, pst.st_dev
    it = {"cls": "build", "project": "p", "path": name, "bytes": 1, "bytes_known": True, "newest": 0, "age_days": 30, "reason": "r", "status": "candidate",
          "_act": {"kind": "tree", "parent": str(parent), "name": name, "dev": dev, "pino": pst.st_ino, "ino": ino, "root": str(parent)}}
    return {"items": [it], "decide": [], "not_checked": [], "network_kept": {}, "roots": [str(r) for r in roots], "stopped_by": None}


# ------------------------------------------------------------ shims
sim_free = "11111111-1111-1111-1111-111111111111"
UD = ["11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222", "33333333-3333-3333-3333-333333333333", "44444444-4444-4444-4444-444444444444"]
DEFAULT_UD = "99999999-9999-9999-9999-999999999999"
(LOGD / "lsof.txt").write_text("p1\nn/tmp/unrelated\n")
(LOGD / "ps.txt").write_text("/bin/zsh\n/usr/bin/login\n")
(LOGD / "tools.log").write_text("")
LSOF_BODY = '[ -n "$SHIPMIRACLE_FAKE_LOG" ] && echo "lsof cwd=$(pwd)" >> "$SHIPMIRACLE_FAKE_LOG"\ncat "$SHIPMIRACLE_FAKE_LSOF"\nexit ${SHIPMIRACLE_FAKE_LSOF_RC:-0}\n'
shim("lsof", LSOF_BODY)
shim("ps", 'cat "$SHIPMIRACLE_FAKE_PS"\n')
shim("xcrun", '''echo "xcrun $*" >> "$SHIPMIRACLE_FAKE_LOG"
case "$*" in
 *" list -j") case "$*" in *XCTestDevices*) cat "$SHIPMIRACLE_FAKE_SIMJSON";; *) printf '{"devices":{"iOS-17":[{"udid":"%s","name":"Default","state":"Shutdown","isAvailable":true}]}}' 99999999-9999-9999-9999-999999999999;; esac;;
 *" delete "*) exit 0;;
esac
''')
shim("docker", '''echo "docker $*" >> "$SHIPMIRACLE_FAKE_LOG"
[ -n "$SHIPMIRACLE_FAKE_DOCKER_DOWN" ] && exit 1
case "$*" in
 "info --format {{.ServerVersion}}") echo "${SHIPMIRACLE_FAKE_DVER:-24.0.7}";;
 "context inspect --format {{.Endpoints.docker.Host}}") echo "${SHIPMIRACLE_FAKE_DOCKER_HOST:-unix:///var/run/docker.sock}";;
 "version --format {{.Client.APIVersion}}") echo "${SHIPMIRACLE_FAKE_API:-1.43}";;
 "buildx inspect") printf 'Name: default\nDriver: %s\n' "${SHIPMIRACLE_FAKE_BUILDER:-docker}";;
 "volume ls -q --filter dangling=true") n=${SHIPMIRACLE_FAKE_DANGLING:-2}; i=0; while [ $i -lt $n ]; do echo unused$i; i=$((i+1)); done;;
 "container ls --filter status=exited -q") echo abc; echo def;;
 "image ls --filter dangling=true -q") echo i1;;
 "volume ls -q") echo namedvol; echo 0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef;;
 *prune*) echo "Total reclaimed space: 1.5GB";;
esac
''')


def write_sim_json():
    (LOGD / "sim.json").write_text(json.dumps({"devices": {"iOS-17": [
        {"udid": UD[0], "name": "Clone 1", "state": "Shutdown", "isAvailable": True},
        {"udid": UD[1], "name": "Booted", "state": "Booted", "isAvailable": True},
        {"udid": UD[2], "name": "Gone", "state": "Shutdown", "isAvailable": False},
        {"udid": UD[3], "name": "Fresh", "state": "Shutdown", "isAvailable": True}]}}))


write_sim_json()

# ------------------------------------------------------------ the world (one registered project with a bit of everything, remote, worktrees, DerivedData, simulators)
OUT = TMP / "outside-victim"; OUT.mkdir(); (OUT / "precious.txt").write_text("keep me")
REMOTE = TMP / "remote.git"; sh(["git", "init", "-q", "--bare", "-b", "main", str(REMOTE)])
P1 = DEV / "proj1"; P1.mkdir()
git(P1, "init", "-q", "-b", "main")
(P1 / "package.json").write_text("{}")
(P1 / ".gitignore").write_text("build/\ndist/\n.next/\ncoverage/\nnode_modules/\n.venv/\nPods/\n*.local\n__pycache__/\n")
git(P1, "add", "."); git(P1, "commit", "-q", "-m", "init", date=OLDDATE)
git(P1, "remote", "add", "origin", str(REMOTE)); git(P1, "push", "-q", "origin", "main"); git(P1, "fetch", "-q", "origin"); git(P1, "remote", "set-head", "origin", "-a")
INIT_SHA = git(P1, "rev-parse", "HEAD").stdout.decode().strip()
(P1 / "build" / "sub").mkdir(parents=True); (P1 / "build" / "sub" / "a.o").write_text("x" * 5000); (P1 / "build" / "link").symlink_to(OUT)
old(P1 / "build")
(P1 / "dist").mkdir(); (P1 / "dist" / "x.js").write_text("recent"); fresh(P1 / "dist")                       # newest file < 7 days
(P1 / ".next").symlink_to(OUT)                                                            # top-level symlink
(P1 / "coverage").mkdir(); (P1 / "coverage" / ".env").write_text("SECRET=1"); old(P1 / "coverage")
(P1 / "node_modules").mkdir(); (P1 / "node_modules" / "m.js").write_text("m")
(P1 / ".venv").mkdir(); (P1 / ".venv" / "v").write_text("v")
(P1 / "Pods").mkdir(); (P1 / "Pods" / "p").write_text("p")
for d in ("node_modules", ".venv", "Pods"):
    old(P1 / d)
(P1 / "__pycache__").mkdir(); (P1 / "__pycache__" / "x.pyc").write_text("p"); old(P1 / "__pycache__")
(P1 / ".gradle").mkdir(); (P1 / ".gradle" / "g").write_text("not ignored"); old(P1 / ".gradle")      # .gradle is not in .gitignore: not git-ignored
# worktrees
WT = H / "wts"; WT.mkdir()
git(P1, "worktree", "add", "-q", str(WT / "merged"), "-b", "merged-branch", INIT_SHA)
(WT / "merged" / "build").mkdir(); (WT / "merged" / "build" / "o").write_text("o" * 3000)
git(P1, "worktree", "add", "-q", str(WT / "dirty"), "-b", "dirty-branch", INIT_SHA); (WT / "dirty" / "README").write_text("tracked? no, modified below")
git(WT / "dirty", "add", "README")                                                         # staged change = uncommitted
git(P1, "worktree", "add", "-q", str(WT / "untracked"), "-b", "untracked-branch", INIT_SHA); (WT / "untracked" / "wip.txt").write_text("work in progress")
git(P1, "worktree", "add", "-q", str(WT / "localonly"), "-b", "local-branch", INIT_SHA); (WT / "localonly" / "notes.local").write_text("only copy")      # ignored, not regenerable
git(P1, "worktree", "add", "-q", str(WT / "locked"), "-b", "locked-branch", INIT_SHA); git(P1, "worktree", "lock", str(WT / "locked"))
git(P1, "worktree", "add", "-q", "--detach", str(WT / "detached"), INIT_SHA)
git(P1, "worktree", "add", "-q", str(WT / "unmerged"), "-b", "unmerged-branch", INIT_SHA)
(WT / "unmerged" / "f.txt").write_text("new"); git(WT / "unmerged", "add", "."); git(WT / "unmerged", "commit", "-q", "-m", "x", date=OLDDATE)    # a commit that is on no remote
# a RECENT pushed commit on main, then a local-only old commit on main (unpushed, ancestor of local main only)
git(P1, "commit", "-q", "--allow-empty", "-m", "recent", date=time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(SCAN_NOW - 3600)))
RECENT_SHA = git(P1, "rev-parse", "HEAD").stdout.decode().strip()
git(P1, "push", "-q", "origin", "main"); git(P1, "fetch", "-q", "origin")
git(P1, "worktree", "add", "-q", str(WT / "recent"), "-b", "recent-branch", RECENT_SHA)
git(P1, "commit", "-q", "--allow-empty", "-m", "local only", date=OLDDATE)
git(P1, "worktree", "add", "-q", str(WT / "unpushed"), "-b", "unpushed-branch", "HEAD")
git(P1, "reset", "-q", "--hard", RECENT_SHA)                                              # main goes back; the local-only commit is now only on unpushed-branch
fetch_head = P1 / ".git" / "FETCH_HEAD"
t20 = SCAN_NOW - 20 * 86400
os.utime(str(fetch_head), (t20, t20))
# helper-role project (must be ignored)
HP = mkproj("helper1")
register(P1, (HP, "helper"))
# DerivedData + simulators
DD = H / "Library/Developer/Xcode/DerivedData"; (DD / "P1-abc").mkdir(parents=True); (DD / "Other-def").mkdir()
(DD / "P1-abc" / "info.plist").write_bytes(plistlib.dumps({"WorkspacePath": str(P1 / "App.xcworkspace")})); (DD / "P1-abc" / "o").write_text("d" * 4000)
(DD / "Other-def" / "info.plist").write_bytes(plistlib.dumps({"WorkspacePath": "/srv/nobody/else/App.xcworkspace"})); (DD / "Other-def" / "o").write_text("z" * 10)
old(DD / "P1-abc"); old(DD / "Other-def")
XS = H / "Library/Developer/XCTestDevices"
for i, u in enumerate(UD):
    (XS / u / "data").mkdir(parents=True); (XS / u / "data" / "f").write_text("s" * 2000)
    old(XS / u, 3)
    if i == 3:
        fresh(XS / u, 3600)
DEFSET = H / "Library/Developer/CoreSimulator/Devices"; (DEFSET / DEFAULT_UD).mkdir(parents=True); (DEFSET / DEFAULT_UD / "f").write_text("default set"); old(DEFSET / DEFAULT_UD, 30)

TREES = dict(p1=P1, hp=HP, dd=DD, xs=XS, out=OUT, wt=WT, defset=DEFSET)


def fps():
    return {k: fingerprint(v) for k, v in TREES.items()}


# ================================================================ preview: read-only
fp0 = fps(); st0 = fingerprint(S)
rc, out, err = shipm("cleanup")
check("preview: exit 0", rc == 0, err)
check("preview: every tree is byte-identical afterwards (project, helper, DerivedData, simulators, outside folder, worktrees)", fps() == fp0)
check("preview: writes no state (cleanup folder absent, state tree unchanged)", not (S / "v1" / "cleanup").exists() and fingerprint(S) == st0)
check("preview: no docker prune was started", "prune" not in tools_log() and "delete" not in tools_log(), tools_log())
check("preview: names the old build folder", "build folder | build" in out, out)
check("preview: header says preview", "Mode: preview" in out)
rc, out, err = shipm("cleanup", "--json")
try:
    J = json.loads(out)["cleanup"]
    check("--json: output parses and carries the report", rc == 0 and J["mode"] == "preview" and "digest" in J and "items" in J)
except ValueError as e:
    J = {"items": [], "decide": [], "skipped": {}, "not_checked": [], "network_kept": {}}
    check("--json: output parses", False, out[:300])
cands = [(i["cls"], i["path"]) for i in J["items"]]
check("scan: build/ and __pycache__ are candidates", ("build", "build") in cands and ("build", "__pycache__") in cands, cands)
check("scan: dist (newest file under 7 days), .next (symlink), .gradle (not git-ignored) are NOT candidates",
      not any(p in ("dist", ".next", ".gradle", "node_modules", ".venv", "Pods") for c, p in cands), cands)
check("skip reasons are named in the report", any("newer than 7 days" in k for k in J["skipped"]) and any("symbolic link" in k for k in J["skipped"]) and any("not rebuildable" in k for k in J["skipped"]), J["skipped"])
check("secret file inside coverage/ -> needs a decision, never a candidate", any(d["path"] == "coverage" and "secret" in d["reason"] for d in J["decide"]) and ("build", "coverage") not in cands, J["decide"])
check("node_modules/.venv/Pods are only counted, never candidates", J["network_kept"] == {"node_modules": 1, ".venv": 1, "Pods": 1}, J["network_kept"])
check("derived: registered project's DerivedData is a candidate", any(c == "derived" and "P1-abc" in p for c, p in cands), cands)
check("derived: unregistered workspace -> needs a decision, not a candidate", any(d["cls"] == "derived" and "Other-def" in d["path"] for d in J["decide"]) and not any("Other-def" in p for c, p in cands), J["decide"])
wtc = [p for c, p in cands if c == "worktree"]
check("worktree: ONLY the merged clean old one is a candidate", len(wtc) == 1 and "merged" in wtc[0], wtc)
check("worktree: stale-fetch note shown in the reason", any("last fetch 20 days ago" in i["reason"] for i in J["items"] if i["cls"] == "worktree"), [i["reason"] for i in J["items"] if i["cls"] == "worktree"])
check("worktree: ignored non-regenerable file -> needs a decision", any(d["cls"] == "worktree" and "localonly" in d["path"] for d in J["decide"]), J["decide"])
sk = J["skipped"]
check("worktree skips: uncommitted/untracked", sk.get("git worktree: has uncommitted or untracked changes") == 2, sk)
check("worktree skips: unmerged commit and unpushed commit (ancestor of local main only)", sk.get("git worktree: not merged into origin/main as of the last fetch") == 2, sk)
check("worktree skips: detached HEAD", sk.get("git worktree: detached HEAD or bare") == 1, sk)
check("worktree skips: locked", sk.get("git worktree: locked") == 1, sk)
check("worktree skips: recent commit (< 3 days)", sk.get("git worktree: a commit from the last 3 days") == 1, sk)
check("worktree: the main worktree (the project folder itself) is never a worktree item or decision", not any("proj1" in x["path"] for x in J["items"] + J["decide"] if x["cls"] == "worktree") and (P1 / ".git").is_dir())
check("simulator: shutdown idle clone is a candidate; unavailable one needs a decision", ("simulator", "XCTestDevices/Clone 1 (11111111)") in cands and any(d["cls"] == "simulator" and "Gone" in d["path"] for d in J["decide"]), (cands, J["decide"]))
check("simulator: booted device skipped, recently used device skipped", sk.get("test simulator: not shut down") == 1 and sk.get("test simulator: used in the last day") == 1, sk)
check("helper-role project's build/ is never touched or listed", not any("helper1" in json.dumps(i) for i in J["items"]) and (HP / "build" / "o.bin").exists())
txt = json.dumps(J)
check("report holds no absolute home path or temp path", str(H) not in txt and str(TMP) not in txt, [m for m in (str(H), str(TMP)) if m in txt])
d_cmds = [i["path"] for i in J["items"] if i["cls"] == "docker"]
check("docker: exactly the two allowed prunes are offered (image, builder), never a volume prune, none with -a/--all", d_cmds == ["docker builder prune -f --filter until=168h", "docker image prune -f"], d_cmds)
check("docker: named volumes, unused volumes and stopped containers are only counted", J["docker_kept"] == {"stopped_containers": 2, "named_volumes": 1, "unused_volumes": 2}, J.get("docker_kept"))
check("docker: unused (dangling) volumes are listed under 'needs your decision' with the manual command, never pruned",
      any(d["cls"] == "docker" and "2 unused volume" in d["path"] and "docker volume ls -f dangling=true" in d["reason"] for d in J["decide"]), J["decide"])
print(json.dumps(J["skipped"], indent=1))

# ================================================================ refusals: off, kill file, busy
rc, out, err = shipm("cleanup", "--run")
check("--run while cleanup.enabled is off: exit 2 and says it is off", rc == 2 and "cleanup is off" in err, (rc, err))
check("--run while off deleted nothing and wrote no state", fps() == fp0 and not (S / "v1" / "cleanup").exists())
rc, out, err = shipm("cleanup", "--scheduled")
check("--scheduled while off: one line, exit 0, nothing deleted", rc == 0 and out.strip().count("\n") == 0 and "off" in out and fps() == fp0, out)
rc, out, err = shipm("cleanup", "--last")
check("--last with no report yet: says so, exit 0", rc == 0 and "No cleanup report yet" in out, out)
rc, out, err = shipm("cleanup", "--last", "--short")
check("--last --short with no run yet", rc == 0 and out.strip() == "Cleanup: no run yet", out)
# bad flags fail closed with a usage line
for args in (["--short"], ["--run", "--last"], ["--run", "--scheduled"], ["bogus"], ["schedule", "sideways"]):
    rc, out, err = shipm("cleanup", *args)
    check("bad usage fails closed (exit 2): %s" % " ".join(args), rc == 2 and fps() == fp0, (rc, err))

# config keys: default false, accepted true through the real CLI
check("config: cleanup.enabled and cleanup.delete default to false", config.get("cleanup.enabled") is False and config.get("cleanup.delete") is False)
rc, out, err = shipm("config", "set", "cleanup.enabled", "on")
check("config set cleanup.enabled on (real shipm config set)", rc == 0, (rc, out, err))
rc, out, err = shipm("config", "get", "cleanup.enabled")
check("config get shows it on", rc == 0 and out.strip().lower() == "true" and config.get("cleanup.enabled") is True, out)
check("config: cleanup.delete still false", config.get("cleanup.delete") is False and config.get("cleanup.enabled") is True)
rc, out, err = shipm("config", "set", "cleanup.delete", "maybe")
check("config set cleanup.delete with a non-boolean is refused", rc != 0, (rc, out, err))

# scheduled: busy
rc, out, err = shipm("cleanup", "--scheduled", env=dict(ENV, SHIPMIRACLE_CLEANUP_HOST="busy"))
check("--scheduled while busy: 'skipped: busy', exit 0, nothing deleted, no report", rc == 0 and "skipped: busy" in out and fps() == fp0 and not (S / "v1" / "cleanup" / "last.md").exists(), out)
# scheduled: delete off -> preview only
rc, out, err = shipm("cleanup", "--scheduled")
check("--scheduled with cleanup.delete off: previews only (note shown), nothing deleted", rc == 0 and "preview: cleanup.delete is off" in out and "Mode: preview" in out and fps() == fp0, out + err)
check("--scheduled preview still writes last.md and runs.json", (S / "v1/cleanup/last.md").is_file() and (S / "v1/cleanup/runs.json").is_file())
rc, out, err = shipm("cleanup", "--last", "--short")
check("--last --short is the one-line digest", rc == 0 and out.startswith("Cleanup ") and "(preview)" in out and out.strip().count("\n") == 0, out)
rc, out, err = shipm("cleanup", "--last")
check("--last prints the saved report without an absolute home path", "# Cleanup report" in out and str(H) not in out and str(TMP) not in out, out[:300])
check("no audit log after a preview", not (S / "v1/cleanup/audit.log").exists() or (S / "v1/cleanup/audit.log").read_text() == "")

# kill file before a run
(C / "cleanup.stop").write_text("")
rc, out, err = shipm("cleanup", "--run")
check("kill file present: --run deletes nothing and says it was stopped", rc == 0 and "kill file" in out and fps() == fp0, out + err)
check("kill file present: the audit log holds no line (nothing was even started)", not (S / "v1/cleanup/audit.log").exists() or (S / "v1/cleanup/audit.log").read_text() == "")
os.unlink(C / "cleanup.stop")

# lsof: an open file inside build/ -> in use; failure modes fail closed
(LOGD / "lsof.txt").write_text("p1\nn%s\n" % (P1 / "build" / "sub" / "a.o"))
rc, out, err = shipm("cleanup", "--json"); j2 = json.loads(out)["cleanup"]
check("in use (fake lsof lists an open file inside): build/ skipped", ("build", "build") not in [(i["cls"], i["path"]) for i in j2["items"]] and any("in use" in k for k in j2["skipped"]), j2["skipped"])
(LOGD / "lsof.txt").write_text("p1\nn%s\n" % (P1 / "build"))
rc, out, err = shipm("cleanup", "--json"); j2 = json.loads(out)["cleanup"]
check("in use (a process has build/ itself as its working folder): build/ skipped, __pycache__ still a candidate", ("build", "build") not in [(i["cls"], i["path"]) for i in j2["items"]] and ("build", "__pycache__") in [(i["cls"], i["path"]) for i in j2["items"]], j2["skipped"])
(LOGD / "lsof.txt").write_text("p1\nn%s\n" % P1)
rc, out, err = shipm("cleanup", "--json"); j2 = json.loads(out)["cleanup"]
check("a process whose working folder is the project root does NOT block its old build folders", ("build", "build") in [(i["cls"], i["path"]) for i in j2["items"]], j2["skipped"])
(LOGD / "lsof.txt").write_text("")
rc, out, err = shipm("cleanup", "--run", "--json")
j3 = json.loads(out)["cleanup"]
check("lsof printing nothing fails closed: nothing deleted, not_checked says lsof", fps() == fp0 and j3["total_items"] == 0 and any("lsof" in x for x in j3["not_checked"]), j3["not_checked"])
setf(SHIPMIRACLE_FAKE_LSOF_RC=2); (LOGD / "lsof.txt").write_text("p1\nn/tmp/unrelated\n")
rc, out, err = shipm("cleanup", "--run", "--json"); j3 = json.loads(out)["cleanup"]
check("lsof exit code 2 fails closed: nothing deleted", fps() == fp0 and j3["total_items"] == 0 and any("lsof" in x for x in j3["not_checked"]), j3["not_checked"])
setf(SHIPMIRACLE_FAKE_LSOF_RC=None)
shim("lsof", "sleep 5\n")
t0 = cleanup.LSOF_T; cleanup.LSOF_T = 0.5
iu = cleanup.snapshot_inuse(cleanup.Context())
cleanup.LSOF_T = t0
check("lsof timeout fails closed (every path counts as in use)", (not iu.ok) and iu.hit("/anything"))
shim("lsof", LSOF_BODY)
(LOGD / "lsof.txt").write_text("p1\nn/tmp/unrelated\n")

# docker situations (read-only scans)
setf(SHIPMIRACLE_FAKE_DOCKER_HOST="tcp://10.0.0.5:2375")
ctx, plan = scan(("docker",))
check("docker: remote context -> class skipped, no prune offered", not plan["items"] and skipped_has(plan, "not a local unix socket"), plan["skipped"])
setf(SHIPMIRACLE_FAKE_DOCKER_HOST=None, SHIPMIRACLE_FAKE_DOCKER_DOWN="1")
ctx, plan = scan(("docker",))
check("docker: daemon down -> nothing offered, 'Not checked' line", not plan["items"] and any("daemon is not running" in x for x in plan["not_checked"]), plan["not_checked"])
setf(SHIPMIRACLE_FAKE_DOCKER_DOWN=None, SHIPMIRACLE_FAKE_DVER="22.0.1")
clear_log()
rep, plan = cleanup.run_once(True, False, classes=("docker",))
tl = tools_log()
prunes = [l for l in tl.split("\n") if "prune" in l]
check("docker: server 22 -> the same two prunes (image, builder), no volume prune, no `docker version` call", sorted(prunes) == ["docker builder prune -f --filter until=168h", "docker image prune -f"] and "volume prune" not in tl and "docker version" not in tl, tl)
setf(SHIPMIRACLE_FAKE_DVER=None)
clear_log()
rep, plan = cleanup.run_once(True, False, classes=("docker",))
tl = tools_log()
prunes = [l for l in tl.split("\n") if "prune" in l]
check("docker: server 24 -> only the two prunes ran, argv exact, no volume prune, none with -a/--all/system/rm",
      sorted(prunes) == ["docker builder prune -f --filter until=168h", "docker image prune -f"] and "volume prune" not in tl and not any(x in tl for x in (" -a", "--all", " system ", " rm ", " rmi ", "volume rm")), tl)
setf(SHIPMIRACLE_FAKE_BUILDER="docker-container"); clear_log()
rep_, plan_ = cleanup.run_once(True, False, classes=("docker",))
setf(SHIPMIRACLE_FAKE_BUILDER=None)
check("docker: buildx driver is not `docker` -> builder prune is NOT started, the image prune still runs", "builder prune" not in tools_log() and "image prune -f" in tools_log() and skipped_has(plan_, "not pruned"), (tools_log(), plan_["skipped"]))
setf(SHIPMIRACLE_FAKE_DANGLING=0)
ctx, plan_ = scan(("docker",))
setf(SHIPMIRACLE_FAKE_DANGLING=None)
check("docker: no unused volumes -> nothing listed under needs-decision", not any(d["cls"] == "docker" for d in plan_["decide"]) and plan_["docker_kept"]["unused_volumes"] == 0, plan_["decide"])
clear_log(); rep, plan = cleanup.run_once(True, False, classes=("docker",))
check("docker: freed size comes from the tool's own 'reclaimed space' line", [i["bytes"] for i in rep["items"]] == [1500000000] * 2, [i["bytes"] for i in rep["items"]])
nodock = TMP / "nodock"; nodock.mkdir()
for n in ("lsof", "ps", "xcrun"):
    shutil.copy(str(FAKE / n), str(nodock / n))
os.symlink("/bin/cat", str(nodock / "cat"))
os.environ["PATH"] = str(nodock)                  # only the shims and cat: there is no docker anywhere on this PATH
ctx, plan = scan(("docker",))
check("docker missing: nothing offered and no complaint", not plan["items"] and not plan["not_checked"] and not any("Docker" in k for k in plan["skipped"]), (plan["not_checked"], plan["skipped"]))
rd = shutil.which("docker", path=ORIG_PATH)
if rd and not ISO._under_temp(rd):
    os.environ["PATH"] = os.path.dirname(rd) + ":/usr/bin:/bin"
    ctx, plan = scan(("docker",))
    check("a test run never starts the REAL docker client (only a stand-in under a temp folder)", not plan["items"] and any("never talks to the real Docker" in x for x in plan["not_checked"]), plan["not_checked"])
os.environ["PATH"] = ENV["PATH"]
# allow-list: direct run_tool refusal (never -a/--all, never anything else)
bad = [["docker", "volume", "prune", "-f"], ["docker", "volume", "prune", "-f", "--filter", "all=1"], ["docker", "image", "prune", "-a", "-f"], ["docker", "image", "prune", "--all", "-f"], ["docker", "system", "prune", "-f"], ["docker", "volume", "prune", "-af"], ["docker", "image", "prune", "-f", "-a"],
       ["docker", "container", "prune", "-f"], ["docker", "rm", "x"], ["docker", "volume", "rm", "namedvol"], ["docker", "builder", "prune", "-f", "--all"], ["docker", "image", "prune", "--all=true"],
       ["rm", "-rf", "/"], ["sh", "-c", "true"], ["git", "-C", "/x", "worktree", "remove", "--force", "/y"], ["git", "-C", "/x", "branch", "-D", "b"], ["git", "-C", "/x", "push"],
       ["lsof", "-i"], ["ps", "aux"], ["xcrun", "simctl", "delete", "all"], ["xcrun", "simctl", "delete", UD[0]], ["xcrun", "simctl", "--set", str(DEFSET), "delete", UD[0]],
       ["xcrun", "simctl", "--set", str(cleanup.xctest_set()), "delete", "all"], ["xcrun", "simctl", "--set", str(cleanup.xctest_set()), "erase", UD[0]]]
clear_log()
for argv in bad:
    try:
        cleanup.run_tool(argv, 5); check("run_tool refuses %s" % " ".join(argv)[:70], False)
    except Exception as e:
        check("run_tool refuses %s" % " ".join(argv)[:70], type(e).__name__ == "SafetyError", repr(e))
check("run_tool: none of the refused commands was started", tools_log() == "", tools_log())

# ================================================================ real run on the world (cleanup.enabled is on now)
clear_log()
(LOGD / "ps.txt").write_text("/bin/zsh\n")
dl = [json.loads(l) for l in (S / "v1/cleanup/audit.log").read_text().strip().split("\n")] if (S / "v1/cleanup/audit.log").exists() else []
nd = sum(1 for r in dl if r["result"] == "deleted")
check("the in-process docker runs above wrote one 'deleted' audit line per prune and a 'deleting' line before each", nd >= 5 and nd == sum(1 for r in dl if r["result"] == "deleting"), [r["result"] for r in dl])
(S / "v1/cleanup/audit.log").unlink()
rc, out, err = shipm("cleanup", "--run")
print(out); print(err)
check("--run (enabled): exit 0, 'Mode: deleted'", rc == 0 and "Mode: deleted" in out, err)
check("build/ deleted; the symlink inside it was removed, NOT followed (outside file survives)", not (P1 / "build").exists() and (OUT / "precious.txt").read_text() == "keep me")
check("__pycache__ deleted", not (P1 / "__pycache__").exists())
check("kept: dist (new), .next (symlink, its target too), coverage (secret), .gradle (not ignored)", (P1 / "dist" / "x.js").exists() and (P1 / ".next").is_symlink() and (P1 / "coverage" / ".env").exists() and (P1 / ".gradle" / "g").exists())
check("kept: node_modules, .venv, Pods", (P1 / "node_modules" / "m.js").exists() and (P1 / ".venv" / "v").exists() and (P1 / "Pods" / "p").exists())
check("helper project untouched", (HP / "build" / "o.bin").exists())
check("DerivedData: registered one deleted, unregistered one kept", not (DD / "P1-abc").exists() and (DD / "Other-def" / "info.plist").exists())
check("merged worktree removed by git worktree remove", not (WT / "merged").exists() and "wts/merged " not in git(P1, "worktree", "list").stdout.decode())
for n in ("dirty", "untracked", "unmerged", "localonly", "locked", "detached", "recent", "unpushed"):
    check("worktree kept: %s" % n, (WT / n).exists())
check("worktree: the branch of the removed worktree is kept", "merged-branch" in git(P1, "branch", "--list").stdout.decode())
check("worktree: unpushed commit still reachable (local-only branch intact)", "local only" in git(P1, "log", "-1", "--format=%s", "unpushed-branch").stdout.decode())
tl = tools_log()
check("simulator: simctl delete ran only for the shutdown idle clone, always with --set <XCTestDevices>",
      [l for l in tl.split("\n") if " delete " in l] == ["xcrun simctl --set %s delete %s" % (XS, UD[0])], tl)
check("simulator: every xcrun call used the XCTestDevices set; the default device set was never asked or touched",
      all(("--set %s " % XS) in l for l in tl.split("\n") if l.startswith("xcrun")) and (DEFSET / DEFAULT_UD / "f").exists() and DEFAULT_UD not in tl, tl)
check("docker: the two prunes ran exactly once each; no volume prune or removal, never -a/--all", sorted(l for l in tl.split("\n") if "prune" in l) == ["docker builder prune -f --filter until=168h", "docker image prune -f"] and "volume prune" not in tl and "volume rm" not in tl, tl)
au = S / "v1/cleanup/audit.log"
lines = au.read_text().strip().split("\n") if au.exists() else []
rows = [json.loads(l) for l in lines]
runs = json.loads((S / "v1/cleanup/runs.json").read_text())
freed = runs["runs"][-1]["items"]
check("audit.log: mode 0600", au.is_file() and (au.stat().st_mode & 0o777) == 0o600, oct(au.stat().st_mode) if au.exists() else "missing")
done = [r for r in rows if r["result"] == "deleted"]
check("audit.log: exactly one 'deleted' line per deletion (== items freed in runs.json)", len(done) == freed and freed >= 6 and {r["result"] for r in rows} == {"deleting", "deleted"}, (len(done), freed, [r["result"] for r in rows]))
check("audit.log: a 'deleting' line is written BEFORE every 'deleted' line, same item", all(rows[i]["result"] == "deleting" and rows[i + 1]["result"] == "deleted" and rows[i]["path"] == rows[i + 1]["path"] for i in range(0, len(rows) - 1, 2)) and len(rows) % 2 == 0, [(r["result"], r["path"][:20]) for r in rows])
check("audit.log: every line has time, class, project, relative path, size, reason; no absolute home path", all(set(r) >= {"ts", "class", "project", "path", "bytes", "reason", "result"} for r in rows) and str(TMP) not in au.read_text(), lines[:2])
check("runs.json: sizes/counts only, with a digest", runs["v"] == 1 and runs["runs"][-1]["digest"].startswith("Cleanup ") and "(preview)" not in runs["runs"][-1]["digest"], runs["runs"][-1])
rc, out, err = shipm("cleanup", "--last", "--short")
check("--last --short after a deleting run: 'freed' digest", rc == 0 and out.startswith("Cleanup ") and "freed" in out and out.strip().count("\n") == 0, out)
rc, out, err = shipm("cleanup", "--last")
check("last.md: 'Mode: deleted', freed list, no absolute home or temp path", "Mode: deleted" in out and "## Freed" in out and str(TMP) not in out, out[:400])
print(out)
mode = (S / "v1/cleanup/last.md").stat().st_mode & 0o777
check("last.md / runs.json are private (0600)", mode == 0o600 and ((S / "v1/cleanup/runs.json").stat().st_mode & 0o777) == 0o600, oct(mode))
fp_after = fps()
rc, out, err = shipm("cleanup", "--run")
check("a second --run finds nothing more to delete", rc == 0 and fps() == fp_after, out[:300])

# runs.json keeps the last 8 runs
for _ in range(9):
    cleanup.run_once(False, True)
check("runs.json keeps only the last 8 runs", len(json.loads((S / "v1/cleanup/runs.json").read_text())["runs"]) == 8)
# audit rotation at 1 MB
au.write_text("x" * (1024 * 1024 + 5)); os.chmod(au, 0o600)
cleanup.audit(cleanup.Context(), {"cls": "build", "project": "p", "path": "b", "bytes": 1, "bytes_known": True, "reason": "r"}, "deleted")
check("audit.log rotates at 1 MB (audit.log.1, new file small, still 0600)", (S / "v1/cleanup/audit.log.1").exists() and au.stat().st_size < 1000 and (au.stat().st_mode & 0o777) == 0o600)

# ================================================================ more worktree cases (P1 and its remote survive the run above)
register(P1)
def mkwt(name, start=INIT_SHA, proj=None, dest=None):
    proj = proj or P1
    git(proj, "worktree", "add", "-q", str(dest or (WT / name)), "-b", "".join(c if c.isalnum() else "_" for c in name) + "-br", start)
    return dest or (WT / name)
W = mkwt("assumed"); (W / "package.json").write_text('{"edited": "hidden from git"}'); git(W, "update-index", "--assume-unchanged", "package.json")
check("setup: git status of the assume-unchanged worktree is clean (the edit is hidden)", git(W, "status", "--porcelain").stdout.strip() == b"")
W = mkwt("skipwt"); (W / "package.json").write_text('{"edited": "hidden too"}'); git(W, "update-index", "--skip-worktree", "package.json")
W = mkwt("freshbuild"); (W / "build").mkdir(); (W / "build" / "o").write_text("x"); fresh(W / "build")
W = mkwt("secretbuild"); (W / "build").mkdir(); (W / "build" / ".env").write_text("T=1")
W = mkwt("nestedgit"); (W / "build").mkdir(); (W / "build" / "o").write_text("x"); git(W / "build", "init", "-q"); (W / "build" / "work.txt").write_text("a repository inside build/")
git(P1, "config", "status.showUntrackedFiles", "no")                      # a repo config that would HIDE untracked files from a plain `git status`
W = mkwt("showun"); (W / "precious.txt").write_text("an untracked file that is the only copy")
fpw = fingerprint(WT)
ctx, plan = scan(("worktree",))
git(P1, "config", "--unset", "status.showUntrackedFiles")
dec = {d["path"]: d["reason"] for d in plan["decide"]}
check("worktree: status.showUntrackedFiles=no in the config does not hide an untracked file (skipped, never offered)", not any("showun" in x for x in paths_of(plan)), paths_of(plan))
check("worktree: assume-unchanged / skip-worktree index flags (can hide edits) -> needs a decision, not a candidate",
      "~/wts/assumed" in dec and "~/wts/skipwt" in dec and "index flag" in dec["~/wts/assumed"] and not any("assumed" in x or "skipwt" in x for x in paths_of(plan)), (dec, paths_of(plan)))
check("worktree: ignored folder newer than 7 days or holding a secret-looking file -> needs a decision", "~/wts/freshbuild" in dec and "~/wts/secretbuild" in dec and not paths_of(plan), (dec, paths_of(plan)))
check("worktree: a .git inside an ignored entry (build/.git, a nested repository) -> needs a decision, kept", "~/wts/nestedgit" in dec and not any("nestedgit" in x for x in paths_of(plan)), (dec, paths_of(plan)))
git(P1, "config", "status.showUntrackedFiles", "no")
rep, plan = cleanup.run_once(True, False, classes=("worktree",))
git(P1, "config", "--unset", "status.showUntrackedFiles")
check("worktree: --run over all of those removes nothing (the whole worktree folder is byte-identical)", fingerprint(WT) == fpw and rep["total_items"] == 0, rep["items"])
check("worktree: the hidden edit and the untracked file are still there", "hidden from git" in (WT / "assumed" / "package.json").read_text() and (WT / "showun" / "precious.txt").exists())
# a project without a stack marker file: a hand-written ignored build/ may be the only copy
def mkremote(P):
    R = TMP / (P.name + "-remote.git"); sh(["git", "init", "-q", "--bare", "-b", "main", str(R)])
    git(P, "remote", "add", "origin", str(R)); git(P, "push", "-q", "origin", "main"); git(P, "fetch", "-q", "origin"); git(P, "remote", "set-head", "origin", "-a")
PN = mkproj("s_wt_nomarker", marker=None, dirs=()); mkremote(PN); register(PN)
W = TMP / "wts-nm"; W.mkdir(); W = mkwt("hand", proj=PN, dest=W / "hand", start="HEAD"); (W / "build").mkdir(); (W / "build" / "hand.c").write_text("int main(){}")
fpw2 = fingerprint(W.parent)
ctx, plan = scan(("worktree",))
check("worktree: ignored build/ in a project WITHOUT a stack marker -> needs a decision, not offered", not paths_of(plan) and any("hand" in d["path"] for d in plan["decide"]), (plan["decide"], plan["skipped"]))
cleanup.run_once(True, False, classes=("worktree",))
check("worktree: --run keeps the hand-written build/ (byte-identical)", fingerprint(W.parent) == fpw2)
register(P1)
# something changes between the scan and the removal: every change aborts that item
W = mkwt("late1"); (W / "build").mkdir(); (W / "build" / "o").write_text("x")
ctx, plan = scan(("worktree",))
check("setup: the 'late1' worktree is a candidate", any("late1" in x for x in paths_of(plan)), (paths_of(plan), dec))
(W / "new-work.txt").write_text("written after the scan")
cleanup.execute(ctx, plan)
it = [i for i in plan["items"] if "late1" in i["path"]][0]
check("worktree: a file created after the scan -> the removal is aborted, nothing lost", it["status"] == "failed" and (W / "new-work.txt").exists(), it)
W = mkwt("late2"); (W / "build").mkdir(); (W / "build" / "o").write_text("x")
ctx, plan = scan(("worktree",))
(LOGD / "lsof.txt").write_text("p1\nn%s\n" % (W / "build" / "o"))
cleanup.execute(ctx, plan)
it = [i for i in plan["items"] if "late2" in i["path"]][0]
check("worktree: a process opens a file after the scan (fresh lsof right before the removal) -> aborted", it["status"] == "failed" and W.exists(), it)
(LOGD / "lsof.txt").write_text("p1\nn/tmp/unrelated\n")
W = mkwt("late5"); (W / "build").mkdir(); (W / "build" / "o").write_text("x")
ctx, plan = scan(("worktree",))
setf(SHIPMIRACLE_FAKE_LSOF_RC=2)
cleanup.execute(ctx, plan)
setf(SHIPMIRACLE_FAKE_LSOF_RC=None)
it = [i for i in plan["items"] if "late5" in i["path"]][0]
check("worktree: lsof fails right before the removal -> fail closed, aborted, worktree kept", it["status"] == "failed" and W.exists() and (W / "build" / "o").exists(), it)
W = mkwt("late3"); (W / "build").mkdir(); (W / "build" / "o").write_text("x")
ctx, plan = scan(("worktree",))
git(W, "commit", "-q", "--allow-empty", "-m", "moved after the scan", date=OLDDATE)
cleanup.execute(ctx, plan)
it = [i for i in plan["items"] if "late3" in i["path"]][0]
check("worktree: HEAD moved after the scan (a new, unpushed commit) -> aborted, commit kept", it["status"] == "failed" and W.exists() and "moved after the scan" in git(W, "log", "-1", "--format=%s").stdout.decode(), it)
W = mkwt("late4"); (W / "build").mkdir(); (W / "build" / "o").write_text("x")
ctx, plan = scan(("worktree",))
shutil.rmtree(str(W)); W.symlink_to(OUT); fpo = fingerprint(OUT)
cleanup.execute(ctx, plan)
it = [i for i in plan["items"] if "late4" in i["path"]][0]
check("worktree: replaced by a symlink after the scan -> refused, the link target is untouched", it["status"] == "failed" and W.is_symlink() and fingerprint(OUT) == fpo, it)
W.unlink(); git(P1, "worktree", "prune")
W = mkwt("good"); (W / "build").mkdir(); (W / "build" / "o").write_text("x")
rep, plan = cleanup.run_once(True, False, classes=("worktree",))
check("worktree: a clean merged old worktree with only an old rebuildable build/ IS removed (the guards are not just refusing everything); its branch stays", not W.exists() and rep["total_items"] >= 1 and "good-br" in git(P1, "branch", "--list").stdout.decode(), rep["items"])
# paths with a space / a newline: the list is read from NUL-separated output
W = mkwt("sp ace", dest=WT / "sp ace"); (W / "build").mkdir(); (W / "build" / "o").write_text("x")
recs = cleanup._parse_worktrees(cleanup.run_tool(["git", "-C", str(P1), "worktree", "list", "--porcelain", "-z"], 10).out)
check("worktree list is parsed from -z output: a path with a space survives intact", any(r["path"] == str(W) for r in recs), [r["path"] for r in recs])
nl = cleanup._parse_worktrees("worktree /a/b\nc\0HEAD abc\0branch refs/heads/x\0\0worktree /d\0HEAD e\0detached\0\0")
check("worktree list -z parsing: a newline inside a path stays inside it (a second record is not forged)", len(nl) == 2 and nl[0]["path"] == "/a/b\nc" and nl[1]["detached"] is True, nl)
try:
    NLW = mkwt("nl", dest=WT / "line\nbreak"); (NLW / "build").mkdir(); (NLW / "build" / "o").write_text("x")
    fpn = fingerprint(NLW)
    rep, plan = cleanup.run_once(True, False, classes=("worktree",))
    check("worktree with a newline in its path: skipped as an odd path, never removed", NLW.exists() and fingerprint(NLW) == fpn and any("odd path" in k for k in rep["skipped"]), rep["skipped"])
except SystemExit as e:
    check("worktree with a newline in its path (git refused to create it here)", True)

# a project root that can never be a cleaning root
check("bad project roots: '/', '/tmp' (too shallow), the home folder and a folder that contains it are refused; a project folder is fine",
      all(cleanup._bad_root(x) for x in ("/", "/tmp", str(H), str(TMP))) and cleanup._bad_root(str(P1)) is None, [cleanup._bad_root(x) for x in ("/", "/tmp", str(H), str(TMP), str(P1))])

# the tool runner: relative and empty PATH entries are dropped, tools start in "/"
os.environ["PATH"] = "relative/bin::" + ENV["PATH"]
check("run_tool PATH: relative and empty entries are dropped, absolute ones kept", "relative/bin" not in cleanup._clean_path() and "" not in cleanup._clean_path().split(":") and cleanup._clean_path().split(":")[0] == str(FAKE), cleanup._clean_path())
clear_log(); cleanup._WHICH.clear(); cleanup.snapshot_inuse(cleanup.Context())
check("run_tool: lsof is started with its working folder set to /", "lsof cwd=/\n" in tools_log(), tools_log())
os.environ["PATH"] = ENV["PATH"]; cleanup._WHICH.clear()

# ================================================================ scenarios (one small project each, scanned in-process; the registry holds only that project)
def only_scenario(name, **kw):
    P = mkproj(name, **kw)
    register(P)
    return P


# symlinked top-level candidate
P = only_scenario("s_symlink", dirs=())
(P / "build").symlink_to(OUT)
fpo = fingerprint(OUT); ctx, plan = scan()
check("symlinked candidate: skipped, never a candidate", not plan["items"] and skipped_has(plan, "is a symbolic link"), plan["skipped"])
rep, plan = cleanup.run_once(True, False, classes=("build",))
check("symlinked candidate: --run leaves the link and its target untouched", (P / "build").is_symlink() and fingerprint(OUT) == fpo)

# symlink INSIDE a tree: the outside file survives
P = only_scenario("s_inner")
os.symlink(str(OUT), str(P / "build" / "to-outside")); os.symlink(str(OUT / "precious.txt"), str(P / "build" / "to-file")); old(P / "build")
rep, plan = cleanup.run_once(True, False, classes=("build",))
check("symlink inside a tree: tree deleted, outside folder and file survive", not (P / "build").exists() and (OUT / "precious.txt").read_text() == "keep me" and len(rep["items"]) == 1, rep["items"])

# other volume (st_dev mocked)
P = only_scenario("s_vol")
fpP = fingerprint(P)
real_stat = os.stat
def fake_stat(path, *a, **k):
    r = real_stat(path, *a, **k)
    if k.get("dir_fd") is not None and path == "build":
        l = list(r); l[2] = r.st_dev + 1
        return os.stat_result(l)
    return r
os.stat = fake_stat
try:
    ctx, plan = scan()
finally:
    os.stat = real_stat
check("other volume (st_dev mocked): skipped, never a candidate", not plan["items"] and skipped_has(plan, "on another volume"), plan["skipped"])
ctx, plan = scan()
plan["items"][0]["_act"]["dev"] += 1
cleanup.execute(ctx, plan)
check("other volume at delete time (device differs from the scan): refused, tree intact", plan["items"][0]["status"] == "failed" and fingerprint(P) == fpP, plan["items"][0])

# realpath outside the root: the scan's parent resolves outside every project -> refused at the last gate
P = only_scenario("s_real"); link = TMP / "linkparent"; link.symlink_to(OUT)
(OUT / "build").mkdir(exist_ok=True); (OUT / "build" / "v").write_text("victim"); fpo = fingerprint(OUT)
plan = crafted(link, "build", [P]); ctx = cleanup.Context(); cleanup.execute(ctx, plan)
check("realpath outside the project root: refused 'not below a project root', outside folder intact", plan["items"][0]["status"] == "failed" and "not below a project root" in plan["items"][0]["error"] and fingerprint(OUT) == fpo, plan["items"][0])
shutil.rmtree(str(OUT / "build"))

# tracked build/
P = only_scenario("s_tracked", extra=lambda P: (git(P, "add", "-f", "build/o.bin"), git(P, "commit", "-q", "-m", "track build", date=OLDDATE)))
ctx, plan = scan()
check("tracked build/: skipped (not rebuildable)", not plan["items"] and skipped_has(plan, "not rebuildable"), plan["skipped"])
# not git-ignored
P = only_scenario("s_unignored", ignore="dist/\n")
ctx, plan = scan()
check("not git-ignored: skipped", not plan["items"] and skipped_has(plan, "not rebuildable"), plan["skipped"])
# no stack marker
P = only_scenario("s_nomarker", marker=None)
ctx, plan = scan()
check("no stack marker file: skipped", not plan["items"] and skipped_has(plan, "not rebuildable"), plan["skipped"])
# not a git repo at all (a plain folder is not a project: it is never listed)
# newest file under 7 days inside an old folder
def newfile(P):
    (P / "build" / "fresh.txt").write_text("fresh"); fresh(P / "build" / "fresh.txt")
P = only_scenario("s_new", extra=newfile)
ctx, plan = scan()
check("newest file under 7 days inside an old folder: skipped", not plan["items"] and skipped_has(plan, "newer than 7 days"), plan["skipped"])
P = only_scenario("s_age")
ctx, plan = scan(now=NOW0 + 5 * 86400)      # judged 5 days after it was made (ctime counts: it cannot be back-dated)
check("age rule: 5 days old is skipped, the report says 'newer than 7 days'", not plan["items"] and skipped_has(plan, "newer than 7 days"), plan["skipped"])
ctx, plan = scan(now=NOW0 + 6.9 * 86400)
check("age rule: 6.9 days old is still skipped", not plan["items"] and skipped_has(plan, "newer than 7 days"))
ctx, plan = scan(now=NOW0 + 7.1 * 86400)
check("age rule: 7.1 days old is a candidate", paths_of(plan) == ["build"], plan["skipped"])
ctx, plan = scan()
check("age rule: 30 days old (scan clock seam) is a candidate and shows its age", paths_of(plan) == ["build"] and plan["items"][0]["age_days"] in (29, 30), plan["items"])
P2 = only_scenario("s_ctime")
os.utime(str(P2 / "build" / "o.bin"), (SCAN_NOW - 40 * 86400,) * 2)      # an old mtime does NOT make a fresh file old: ctime is fresh at scan time
ctx, plan = scan(now=NOW0 + 3 * 86400)
check("a file with an old mtime but a fresh ctime (cp -p, unzip) keeps its folder", not plan["items"] and skipped_has(plan, "newer than 7 days"), plan["skipped"])
# secret file inside
P = only_scenario("s_secret", extra=lambda P: ((P / "build" / "id_rsa").write_text("k"), old(P / "build")))
ctx, plan = scan()
check("secret-looking file inside (id_rsa): needs a decision, not a candidate", not plan["items"] and [d["path"] for d in plan["decide"]] == ["build"], (plan["items"], plan["decide"]))
rep, plan = cleanup.run_once(True, False, classes=("build",))
check("secret file: --run keeps the folder", (P / "build" / "id_rsa").exists())

# in use (fake lsof), fail-closed through a real delete run
P = only_scenario("s_use"); fpP = fingerprint(P)
(LOGD / "lsof.txt").write_text("p1\nn%s\n" % (P / "build" / "o.bin"))
rep, plan = cleanup.run_once(True, False, classes=("build",))
check("in use: --run keeps the folder (byte-identical project)", fingerprint(P) == fpP and skipped_has(plan, "in use"), plan["skipped"])
(LOGD / "lsof.txt").write_text("")
rep, plan = cleanup.run_once(True, False, classes=("build",))
check("lsof failure (empty output): --run deletes nothing (byte-identical project) and says why", fingerprint(P) == fpP and any("lsof" in x for x in rep["not_checked"]), rep["not_checked"])
(LOGD / "lsof.txt").write_text("p1\nn/tmp/unrelated\n")

# inode changed / swapped to a symlink between scan and delete
P = only_scenario("s_swap"); ctx, plan = scan()
shutil.rmtree(str(P / "build")); (P / "build").symlink_to(OUT)
fpo = fingerprint(OUT); cleanup.execute(ctx, plan)
check("swapped to a symlink before delete: refused, victim intact, link still there", plan["items"][0]["status"] == "failed" and (P / "build").is_symlink() and fingerprint(OUT) == fpo, plan["items"][0])
os.unlink(str(P / "build"))
(P / "build").mkdir(); (P / "build" / "o.bin").write_text("x"); old(P / "build"); ctx, plan = scan()
shutil.rmtree(str(P / "build")); (P / "build").mkdir(); (P / "build" / "new").write_text("n")
cleanup.execute(ctx, plan)
check("inode changed (replaced by another folder) before delete: refused, new content intact", plan["items"][0]["status"] == "failed" and (P / "build" / "new").exists(), plan["items"][0])
(P / "build" / "new").unlink(); (P / "build").rmdir(); (P / "build").mkdir(); (P / "build" / "o.bin").write_text("x"); old(P / "build")
ctx, plan = scan(); plan["items"][0]["_act"]["pino"] += 1
cleanup.execute(ctx, plan)
check("parent folder replaced before delete (parent inode differs): refused", plan["items"][0]["status"] == "failed" and (P / "build" / "o.bin").exists(), plan["items"][0])

# caps (module constants lowered: the real values are 200 items / 50 GiB)
P = only_scenario("s_cap", dirs=("build", "dist", ".next", "coverage"))
mi = cleanup.MAX_ITEMS; cleanup.MAX_ITEMS = 2
try:
    rep, plan = cleanup.run_once(True, False, classes=("build",))
finally:
    cleanup.MAX_ITEMS = mi
left = [d for d in ("build", "dist", ".next", "coverage") if (P / d).exists()]
check("cap on items: only 2 deleted, the rest reported as 'cap reached'", len(left) == 2 and rep["cap_reached"] == 2 and rep["total_items"] == 2 and any("cap reached" in k for k in rep["skipped"]), (left, rep["skipped"]))
check("cap constants are the documented 200 items / 50 GiB", cleanup.MAX_ITEMS == 200 and cleanup.MAX_BYTES == 50 * 1024 ** 3)
for d in ("build", "dist", ".next", "coverage"):
    if not (P / d).exists():
        (P / d).mkdir(); (P / d / "o.bin").write_text("x" * 3000)
    old(P / d)
mb = cleanup.MAX_BYTES; cleanup.MAX_BYTES = 4096
try:
    rep, plan = cleanup.run_once(True, False, classes=("build",))
finally:
    cleanup.MAX_BYTES = mb
left = [d for d in ("build", "dist", ".next", "coverage") if (P / d).exists()]
check("cap on bytes: deleting stops before the byte cap is exceeded", len(left) >= 1 and rep["cap_reached"] >= 1 and rep["total_bytes"] <= 4096, (left, rep["total_bytes"], rep["cap_reached"]))
plan = {"items": [dict(cls="build", project="p", path="b%d" % i, bytes=20 * 1024 ** 3, bytes_known=True, status="candidate") for i in range(4)]}
cleanup._apply_caps(cleanup.Context(), plan)
check("cap 50 GiB (scan side): third 20 GiB item is capped", [i["status"] for i in plan["items"]] == ["candidate", "candidate", "cap", "cap"])

# global kill via cleanup.stop after the FIRST item
P = only_scenario("s_kill", dirs=("build", "dist", ".next"))
rm0 = cleanup.rm_tree; calls = []
def rm_then_stop(*a, **k):
    rm0(*a, **k); calls.append(1)
    (C / "cleanup.stop").write_text("")
cleanup.rm_tree = rm_then_stop
try:
    rep, plan = cleanup.run_once(True, False, classes=("build",))
finally:
    cleanup.rm_tree = rm0
    if (C / "cleanup.stop").exists():
        os.unlink(C / "cleanup.stop")
survivors = [d for d in ("build", "dist", ".next") if (P / d).exists()]
check("kill file appearing mid-run (after the first item): one item deleted, the others kept, report says stopped", len(calls) == 1 and len(survivors) == 2 and any("kill file" in x for x in rep["not_checked"]) and rep["total_items"] == 1, (calls, survivors, rep["not_checked"]))

# tracked Build/ (a different case from the allowed name build): never mistaken for build/, never offered
P = only_scenario("s_case", dirs=())
(P / "Build").mkdir(); (P / "Build" / "s.c").write_text("tracked source"); git(P, "add", "-f", "Build"); git(P, "commit", "-q", "-m", "tracked Build", date=OLDDATE); old(P / "Build")
try:
    (P / "build").mkdir(); (P / "build" / "o").write_text("x"); old(P / "build"); both = True       # only on a case-sensitive volume are they two folders
except OSError:
    both = False
fpP = fingerprint(P / "Build")
ctx, plan = scan()
check("tracked Build/ (%s volume): neither Build/ nor build/ is offered" % ("case-sensitive" if both else "case-insensitive"), not plan["items"], plan["items"])
rep, plan = cleanup.run_once(True, False, classes=("build",))
check("tracked Build/: --run keeps its tracked source byte-identical", fingerprint(P / "Build") == fpP and (P / "Build" / "s.c").read_text() == "tracked source", rep["items"])

# audit log trouble: a 'deleting' line is written while the folder still exists; if it cannot be written nothing is deleted
P = only_scenario("s_audit"); seen = []
audit0 = cleanup.audit
def spy(ctx, it, result):
    seen.append((it["path"], result, (P / "build").exists())); return audit0(ctx, it, result)
cleanup.audit = spy
try:
    rep, plan = cleanup.run_once(True, False, classes=("build",))
finally:
    cleanup.audit = audit0
check("audit: a 'deleting' line is written BEFORE the folder is removed, then a 'deleted' line", [(x[1], x[2]) for x in seen if x[0] == "build"] == [("deleting", True), ("deleted", False)], seen)
P = only_scenario("s_audit2"); fpP = fingerprint(P)
def bad_audit(ctx, it, result):
    raise OSError("disk full")
cleanup.audit = bad_audit
try:
    ctx, plan = scan(); ok0 = cleanup.execute(ctx, plan)
finally:
    cleanup.audit = audit0
check("audit line cannot be written: nothing is deleted (byte-identical), the item is marked failed", fingerprint(P) == fpP and plan["items"][0]["status"] == "failed" and ok0["count"] == 0, plan["items"][0])
if os.geteuid() != 0:
    auf = S / "v1/cleanup/audit.log"; auf.touch(); os.chmod(auf, 0o400)
    try:
        rep, plan = cleanup.run_once(True, True)
    finally:
        os.chmod(auf, 0o600)
    check("audit.log not writable (chmod 400): --run becomes a preview, nothing deleted, the report says so", fingerprint(P) == fpP and rep["mode"] == "preview" and any("not writable" in x for x in rep["not_checked"]), (rep["mode"], rep["not_checked"]))
    sd = S / "v1" / "cleanup"; sdd = TMP / "cleanup-state-moved"
    os.rename(str(sd), str(sdd)); os.symlink(str(OUT), str(sd)); fpo = fingerprint(OUT)
    try:
        rep, plan = cleanup.run_once(True, True)
    finally:
        os.unlink(str(sd)); os.rename(str(sdd), str(sd))
    check("state folder is a symlink (unwritable by our rules): preview only, nothing deleted, nothing written through the link", fingerprint(P) == fpP and fingerprint(OUT) == fpo and rep["mode"] == "preview", (rep["mode"], rep["not_checked"]))
wo = cleanup.write_outputs
def bad_w(*a):
    raise OSError("no space left")
cleanup.write_outputs = bad_w
try:
    rep, plan = cleanup.run_once(True, True)
finally:
    cleanup.write_outputs = wo
check("saving the report fails after deleting: the report is still returned and says it was not saved", rep["mode"] == "deleted" and not (P / "build").exists() and any("could not be saved" in x for x in rep["not_checked"]), rep["not_checked"])

# ---- round 3: what makes a class-1 folder "ignored", and what may hide inside it
def ign_scn(name, ignore, extra=None, dirs=("build",)):
    P = only_scenario(name, ignore=ignore, dirs=dirs, extra=extra)
    fp = fingerprint(P); ctx, plan = scan(); return P, fp, ctx, plan
P, fp, ctx, plan = ign_scn("s_ok_gi", "build/\n")
check("ignored by a TRACKED .gitignore: eligible", paths_of(plan) == ["build"], (plan["skipped"], plan["decide"]))
def nested(P):
    git(P / "build", "init", "-q"); (P / "build" / "work.txt").write_text("only copy"); old(P / "build")
P, fp, ctx, plan = ign_scn("s_nested", "build/\n", extra=nested)
check("class-1 folder holding a nested .git (a repository): needs a decision, not a candidate", not plan["items"] and any(d["path"] == "build" and ".git" in d["reason"] for d in plan["decide"]), (plan["items"], plan["decide"]))
cleanup.run_once(True, False, classes=("build",))
check("nested repository inside build/: --run keeps the project byte-identical", fingerprint(P) == fp)
def wtdist(P):
    git(P, "worktree", "add", "-q", "-b", "gh-pages", "dist"); (P / "dist" / "unsaved.txt").write_text("uncommitted work"); old(P / "dist")
P, fp, ctx, plan = ign_scn("s_wtdist", "dist/\n", extra=wtdist, dirs=())
check("a linked worktree (git worktree add dist gh-pages) with an uncommitted file inside dist/: needs a decision", not plan["items"] and any(d["path"] == "dist" for d in plan["decide"]), (plan["items"], plan["decide"], plan["skipped"]))
cleanup.run_once(True, False, classes=("build",))
check("worktree inside dist/: --run keeps it byte-identical (the uncommitted file survives)", fingerprint(P) == fp and (P / "dist" / "unsaved.txt").exists())
# an ignore rule that only the user's own global excludes file has
gex = TMP / "global-excludes"; gex.write_text("build/\n")
subprocess.run(["git", "config", "--global", "core.excludesFile", str(gex)], env=ENV, check=True)
P, fp, ctx, plan = ign_scn("s_global", "dist/\n")
chk = subprocess.run(["git", "-C", str(P), "check-ignore", "-q", "build"], env=ENV).returncode
check("setup: with the user's global excludes the owner's own git DOES ignore build/", chk == 0, chk)
check("ignored only by a global excludes file: NOT eligible (the runner switches global excludes off), not offered", not plan["items"], (plan["items"], plan["decide"], plan["skipped"]))
cleanup.run_once(True, False, classes=("build",))
subprocess.run(["git", "config", "--global", "--unset", "core.excludesFile"], env=ENV)
check("global-excludes-only name: --run keeps it byte-identical", fingerprint(P) == fp)
def infoexcl(P):
    (P / ".git" / "info").mkdir(exist_ok=True); (P / ".git" / "info" / "exclude").write_text("build/\n")
P, fp, ctx, plan = ign_scn("s_infoex", "dist/\n", extra=infoexcl)
check("ignored only by .git/info/exclude: needs a decision (reason names info/exclude), not a candidate", not plan["items"] and any(d["path"] == "build" and "info/exclude" in d["reason"] for d in plan["decide"]), (plan["items"], plan["decide"]))
cleanup.run_once(True, False, classes=("build",))
check("info/exclude-only name: --run keeps it byte-identical", fingerprint(P) == fp)
P, fp, ctx, plan = ign_scn("s_negated", "build/\n!build/\n")
check("a negated rule (!build/) does not ignore: not eligible", not plan["items"], (plan["items"], plan["decide"], plan["skipped"]))
cleanup.run_once(True, False, classes=("build",))
check("negated-rule project: --run keeps it byte-identical", fingerprint(P) == fp)

# ---- --run is the owner's act: refused inside a Claude chat (exit 4); preview, --scheduled and --catch-up still work
P = only_scenario("s_chat"); fp = fingerprint(P)
for label, extra in (("CLAUDECODE set", dict(CLAUDECODE="1")), ("SDK entrypoint", dict(CLAUDE_CODE_ENTRYPOINT="sdk-cli"))):
    cenv = dict(ENV, SHIPMIRACLE_ENFORCE_OWNER="1", **extra)
    rc, out, err = shipm("cleanup", "--run", env=cenv)
    check("--run inside a chat (%s): refused, exit 4, nothing deleted (byte-identical)" % label, rc == 4 and "owner" in err.lower() and fingerprint(P) == fp, (rc, out, err))
    rc, out, err = shipm("cleanup", env=cenv)
    check("preview inside a chat (%s) still works and deletes nothing" % label, rc == 0 and "Mode: preview" in out and fingerprint(P) == fp, (rc, err))
    rc, out, err = shipm("cleanup", "--scheduled", env=cenv)
    check("--scheduled inside a chat (%s) still works (launchd's call; delete is off: a preview)" % label, rc == 0 and "Mode: preview" in out and fingerprint(P) == fp, (rc, out[:200], err))
    rc, out, err = shipm("cleanup", "--catch-up", env=dict(cenv, SHIPMIRACLE_CLEANUP_NOW="0"))
    check("--catch-up inside a chat (%s) still works (one line)" % label, rc == 0 and out.strip().count("\n") == 0 and out.startswith("cleanup:"), (rc, out, err))
# the run outside a chat is the control: it deletes
rc, out, err = shipm("cleanup", "--run")
check("control: the same --run outside a chat deletes the build folder", rc == 0 and not (P / "build").exists(), (rc, out, err))

# ================================================================ round 4
# ---- git filter drivers (`filter.<name>.clean` runs a command whenever git re-hashes a file) are never run by the scan or the removal
PF = mkproj("s_filter", dirs=()); mkremote(PF); register(PF)
MARK = TMP / "FILTER-RAN"
git(PF, "config", "filter.x.clean", "touch %s; cat" % MARK); git(PF, "config", "filter.x.smudge", "cat")
(TMP / "wts-f").mkdir()
W = mkwt("flt", proj=PF, dest=TMP / "wts-f" / "flt", start="HEAD")
(W / ".gitattributes").write_text("* filter=x\n"); (W / "f.txt").write_text("hi")
git(W, "-c", "filter.x.clean=cat", "add", "-A"); git(W, "-c", "filter.x.clean=cat", "commit", "-q", "-m", "w", date=OLDDATE)
git(W, "push", "-q", "origin", "flt-br:main"); git(PF, "fetch", "-q", "origin")
def dirty_stat():
    """Make git's stat cache stale so a plain `git status` has to re-hash f.txt (and so run the clean filter)."""
    t = time.time() - 40 * 86400
    (W / "f.txt").write_text("hi"); os.utime(str(W / "f.txt"), (t, t)); time.sleep(1.1); (W / "f.txt").write_text("hi")
if MARK.exists():
    MARK.unlink()
dirty_stat(); subprocess.run(["git", "-C", str(W), "status", "--porcelain"], env=ENV, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
check("control: a plain `git status` DOES run the filter command (so the test can see it)", MARK.exists())
MARK.unlink(); dirty_stat()
ctx, plan = scan(("worktree",))
cand = [i for i in plan["items"] if "flt" in i["path"]]
check("filter driver: the scan never runs the clean command (marker file never created)", not MARK.exists() and len(cand) == 1, (MARK.exists(), plan["decide"], plan["skipped"]))
check("filter driver: the names are found from the config without running anything", ctx.filter_names(str(W), str(PF)) == ["x"], ctx.filter_names(str(W), str(PF)))
dirty_stat(); cleanup.execute(ctx, plan)
check("filter driver: the removal never runs it either, and the clean merged worktree IS still removed", not MARK.exists() and cand[0]["status"] == "freed" and not W.exists(), (cand[0], MARK.exists()))
W2 = mkwt("flt2", proj=PF, dest=TMP / "wts-f" / "flt2", start="origin/main")
git(PF, "config", "filter.we ird.clean", "cat")
ctx, plan = scan(("worktree",))
check("an odd driver name (a space) -> filter_names is None and the worktree goes to 'needs your decision', is kept", ctx.filter_names(str(PF)) is None and not paths_of(plan) and any("flt2" in d["path"] for d in plan["decide"]) and W2.exists(), (plan["decide"], plan["skipped"]))
git(PF, "config", "--unset", "filter.we ird.clean")

# ---- an uncommitted .gitignore rule is not trusted
def gi_edit(P):
    (P / ".gitignore").write_text("x/\nbuild/\n"); (P / "build").mkdir(); (P / "build" / "handmade.sh").write_text("precious"); old(P / "build")
P, fp, ctx, plan = ign_scn("s_gi_unc", "x/\n", extra=gi_edit, dirs=())
check(".gitignore with an uncommitted edit: build/ goes to 'needs your decision' (reason names the uncommitted .gitignore), not a candidate", not plan["items"] and any(".gitignore has uncommitted changes" in d["reason"] for d in plan["decide"]), (plan["items"], plan["decide"]))
cleanup.run_once(True, False, classes=("build",))
check("uncommitted .gitignore: --run keeps the hand-made build/ (byte-identical)", fingerprint(P) == fp and (P / "build" / "handmade.sh").exists())
def gi_staged(P):
    gi_edit(P); git(P, "add", ".gitignore")
P, fp, ctx, plan = ign_scn("s_gi_staged", "x/\n", extra=gi_staged, dirs=())
check(".gitignore edit that is staged but not committed: needs a decision, not a candidate", not plan["items"] and any(".gitignore has uncommitted changes" in d["reason"] for d in plan["decide"]), (plan["items"], plan["decide"]))
cleanup.run_once(True, False, classes=("build",))
check("staged-only .gitignore: --run keeps the hand-made build/", fingerprint(P) == fp)
def gi_link(P):
    (P / ".gitignore").unlink(); (P / "ign.txt").write_text("build/\n"); os.symlink("ign.txt", str(P / ".gitignore")); git(P, "add", "-A"); git(P, "commit", "-q", "-m", "link", date=OLDDATE)
    (P / "build").mkdir(); (P / "build" / "h.sh").write_text("precious"); old(P / "build")
P, fp, ctx, plan = ign_scn("s_gi_link", "x/\n", extra=gi_link, dirs=())
check("a .gitignore that is a symlink: its rule is not trusted, build/ is not a candidate", not plan["items"], (plan["items"], plan["decide"], plan["skipped"]))
cleanup.run_once(True, False, classes=("build",))
check("symlinked .gitignore: --run keeps build/ (byte-identical)", fingerprint(P) == fp)

# ---- a repository hiding inside a class-1 folder: bare, separate git dir, a gitdir: file
def barerepo(P):
    subprocess.run(["git", "clone", "-q", "--bare", str(P), str(P / "build" / "mirror.git")], env=ENV, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); old(P / "build")
P, fp, ctx, plan = ign_scn("s_bare", "build/\n", extra=barerepo, dirs=("build",))
check("a bare repository (git clone --bare) inside build/: needs a decision, not a candidate", not plan["items"] and any(d["path"] == "build" and ".git inside" in d["reason"] for d in plan["decide"]), (plan["items"], plan["decide"]))
cleanup.run_once(True, False, classes=("build",))
check("bare repository inside build/: --run keeps it (byte-identical)", fingerprint(P) == fp and (P / "build" / "mirror.git" / "HEAD").exists())
def sepdir(P):
    (P / "build" / "wc").mkdir(); subprocess.run(["git", "init", "-q", "--separate-git-dir", str(P / "build" / "gd"), str(P / "build" / "wc")], env=ENV, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); old(P / "build")
P, fp, ctx, plan = ign_scn("s_sep", "build/\n", extra=sepdir, dirs=("build",))
check("a repository with a separate git dir inside build/: needs a decision", not plan["items"] and any(d["path"] == "build" for d in plan["decide"]), (plan["items"], plan["decide"]))
cleanup.run_once(True, False, classes=("build",))
check("separate-gitdir repository inside build/: --run keeps it", fingerprint(P) == fp and (P / "build" / "gd").is_dir())
def gitfile(P):
    (P / "build" / "x").mkdir(); (P / "build" / "x" / "link.git").write_text("gitdir: /elsewhere\n"); old(P / "build")
P, fp, ctx, plan = ign_scn("s_gitfile", "build/\n", extra=gitfile, dirs=("build",))
check("a regular file x.git that starts with 'gitdir:': needs a decision, not a candidate", not plan["items"] and any(d["path"] == "build" for d in plan["decide"]), (plan["items"], plan["decide"]))
cleanup.run_once(True, False, classes=("build",))
check("gitdir: file inside build/: --run keeps it", fingerprint(P) == fp)
def plainfile(P):
    (P / "build" / "x").mkdir(); (P / "build" / "x" / "link.git").write_text("not a link\n"); old(P / "build")
P, fp, ctx, plan = ign_scn("s_plaingit", "build/\n", extra=plainfile, dirs=("build",))
check("control: an ordinary file named *.git without 'gitdir:' is fine (candidate)", paths_of(plan) == ["build"], (plan["decide"], plan["skipped"]))

# ---- things that change between the scan and the deletion
W = mkwt("late6"); (W / "build").mkdir(); (W / "build" / "o").write_text("x")
register(P1); ctx, plan = scan(("worktree",))
(W / "build" / "late.o").write_text("a new file in an ignored folder (git status stays clean)")
cleanup.execute(ctx, plan)
it = [i for i in plan["items"] if "late6" in i["path"]][0]
check("worktree: an ignored entry changed after the scan -> removal aborted ('ignored entries changed'), worktree and the new file kept", it["status"] == "failed" and "ignored entries changed" in it.get("error", "") and (W / "build" / "late.o").exists(), it)
def two(P):
    (P / "build" / "sub").mkdir(); (P / "build" / "sub" / "a").write_text("a"); old(P / "build")
P = only_scenario("s_mid1", dirs=("build",), extra=two)
ctx, plan = scan(); (P / "build" / "sub" / ".git").mkdir()
ex = cleanup.execute(ctx, plan)
check("a .git folder that appears inside the item after the scan: deletion stops, nothing in that folder deleted, item failed", plan["items"][0]["status"] == "failed" and (P / "build" / "sub" / "a").exists() and (P / "build" / "sub" / ".git").exists() and ex["count"] == 0, plan["items"][0])
P = only_scenario("s_mid2", dirs=("build",), extra=two)
ctx, plan = scan(); (P / "build" / "sub" / ".env").write_text("TOKEN=1")
ex = cleanup.execute(ctx, plan)
check("a secret-looking file (.env) that appears inside the item after the scan: deletion stops, the secret and its folder survive", plan["items"][0]["status"] == "failed" and (P / "build" / "sub" / ".env").exists() and (P / "build" / "sub" / "a").exists() and ex["count"] == 0, plan["items"][0])

# ---- config: turning ON a switch that lets cleanup delete asks the owner (off is free)
from shipmiracle import owner  # noqa: E402
asked = []; conf0 = owner.confirm
owner.confirm = lambda *a, **k: asked.append(a[:2])
try:
    config.set("cleanup.enabled", "on"); config.set("cleanup.delete", "true"); config.set("cleanup.enabled", "off"); config.set("cleanup.delete", "false")
    n_after_off = len(asked)
    config.set("cleanup.enabled", "true"); config.set("cleanup.delete", "off")
finally:
    owner.confirm = conf0
check("config: turning cleanup.enabled / cleanup.delete ON asks the owner gate with the key in the hint; turning them off does not",
      [a[1] for a in asked[:2]] == ["shipm config set cleanup.enabled on", "shipm config set cleanup.delete on"] and n_after_off == 2 and [a[1] for a in asked[2:]] == ["shipm config set cleanup.enabled on"], asked)
check("config: after the stubbed checks the values are what was set (enabled on, delete off)", config.get("cleanup.enabled") is True and config.get("cleanup.delete") is False)
rc, out, err = shipm("config", "set", "cleanup.delete", "on")
check("sandbox: the real `shipm config set cleanup.delete on` still works unprompted (the owner check is a no-op in a sandbox)", rc == 0 and config.get("cleanup.delete") is True, (rc, out, err))
shipm("config", "set", "cleanup.delete", "off")

# ---- every git call is hardened: protocol.allow=never, core.pager=cat, GIT_NO_LAZY_FETCH=1 (a logging wrapper in front of the real git)
GS = TMP / "gitshim"; GS.mkdir(); realgit = shutil.which("git", path=ORIG_PATH)
(GS / "git").write_text('#!/bin/sh\nprintf "nolazy=%%s :: %%s\\n" "$GIT_NO_LAZY_FETCH" "$*" >> "$SHIPMIRACLE_FAKE_GITLOG"\nexec %s "$@"\n' % realgit); (GS / "git").chmod(0o755)
setf(SHIPMIRACLE_FAKE_GITLOG=str(LOGD / "git.log")); (LOGD / "git.log").write_text("")
os.environ["PATH"] = str(GS) + ":" + ENV["PATH"]
register(P1)
cleanup.run_once(False, False, classes=("build", "worktree"))
os.environ["PATH"] = ENV["PATH"]
gl = [l for l in (LOGD / "git.log").read_text().split("\n") if l.strip()]
check("git calls were seen by the wrapper (the check below is not vacuous)", len(gl) >= 8, len(gl))
check("every git call carries -c protocol.allow=never and -c core.pager=cat", all("protocol.allow=never" in l and "core.pager=cat" in l for l in gl), [l[:200] for l in gl if not ("protocol.allow=never" in l and "core.pager=cat" in l)][:3])
check("every git call runs with GIT_NO_LAZY_FETCH=1", all(l.startswith("nolazy=1 ::") for l in gl), [l[:100] for l in gl if not l.startswith("nolazy=1 ::")][:3])
check("no git call can use a user/global config or hook: core.hooksPath=/dev/null, core.excludesFile=/dev/null, fsmonitor off", all("core.hooksPath=/dev/null" in l and "core.excludesFile=/dev/null" in l and "core.fsmonitor=false" in l for l in gl))
setf(SHIPMIRACLE_FAKE_GITLOG=None)

# ================================================================ round 5
# ---- a `!` line in the root .gitignore may re-include a hand-made file below build/
def notes(P):
    (P / "build" / "notes.md").write_text("precious hand-written notes"); old(P / "build")
for nm, ign in (("s_neg1", "build/\n!build/notes.md\n"), ("s_neg2", "build/*\n!build/notes.md\n")):
    P, fp, ctx, plan = ign_scn(nm, ign, extra=notes)
    check("root .gitignore %r: build/ -> needs a decision (a ! line re-includes something under it), not a candidate" % ign.replace("\n", " | "), not plan["items"] and (any(d["path"] == "build" and "re-includes" in d["reason"] for d in plan["decide"]) or (ign.startswith("build/*") and skipped_has(plan, "not rebuildable"))), (plan["items"], plan["decide"], plan["skipped"]))
    cleanup.run_once(True, False, classes=("build",))
    check("... and --run keeps notes.md (project byte-identical)", fingerprint(P) == fp and (P / "build" / "notes.md").exists())
P, fp, ctx, plan = ign_scn("s_neg_other", "build/\n!docs/x\n")
check("a ! line about an unrelated anchored path (!docs/x) does not block build/: still eligible", paths_of(plan) == ["build"], (plan["items"], plan["decide"]))
table = [(["*.md"], "build", True), (["build"], "build", True), (["notes.md"], "build", True), (["**/x"], "build", True), (["build/x"], "build", True), (["/build/x"], "build", True), (["Build/x"], "build", True),
         (["docs/x"], "build", False), (["/docs"], "build", False), (["docs/*.md"], "build", False), (["docs/x"], "docs", True), ([], "build", False), (None, "build", True), (["a", "docs/x"], "build", True)]
bad_rows = [(n, nm, want, cleanup._negation_reaches(n, nm)) for n, nm, want in table if cleanup._negation_reaches(n, nm) is not want]
check("_negation_reaches table (%d rows): conservative, only an anchored literal path to somewhere else is unrelated" % len(table), not bad_rows, bad_rows)

# ---- worktrees: its own .gitignore re-includes; a .gitmodules; the report's Note line
PW = mkproj("s_wt_neg", ignore="build/\n!build/keep.md\n", dirs=()); mkremote(PW); register(PW)
W = mkwt("neg", proj=PW, dest=TMP / "wts-neg" / "neg", start="HEAD") if (TMP / "wts-neg").mkdir() is None else None
(W / "build").mkdir(); (W / "build" / "o").write_text("x")
fpw = fingerprint(W.parent)
ctx, plan = scan(("worktree",))
check("worktree whose own .gitignore re-includes something under the ignored folder: needs a decision, not a candidate", not plan["items"] and any("re-includes" in d["reason"] for d in plan["decide"]), (plan["items"], plan["decide"], plan["skipped"]))
cleanup.run_once(True, False, classes=("worktree",))
check("... --run keeps it (byte-identical)", fingerprint(W.parent) == fpw)
register(P1)
W = mkwt("submod"); (W / ".gitmodules").write_text('[submodule "x"]\n\tpath = x\n\turl = ./x\n')
git_log = LOGD / "git2.log"
gs = TMP / "gitshim2"; gs.mkdir()
(gs / "git").write_text('#!/bin/sh\nprintf "%%s\\n" "$*" >> "$SHIPMIRACLE_FAKE_GITLOG"\nexec %s "$@"\n' % realgit); (gs / "git").chmod(0o755)
setf(SHIPMIRACLE_FAKE_GITLOG=str(git_log)); git_log.write_text("")
os.environ["PATH"] = str(gs) + ":" + ENV["PATH"]
fpw = fingerprint(W)
ctx, plan = scan(("worktree",))
os.environ["PATH"] = ENV["PATH"]
sub_calls = [l for l in git_log.read_text().split("\n") if "-C %s " % W in l or l.endswith("-C %s" % W)]
setf(SHIPMIRACLE_FAKE_GITLOG=None)
check("worktree with a .gitmodules: needs a decision, not a candidate", not any("submod" in x for x in paths_of(plan)) and any("submod" in d["path"] and "submodules" in d["reason"] for d in plan["decide"]), (plan["decide"],))
check("worktree with a .gitmodules: git is never started inside it (no `git status` before the verdict)", not any(" status" in l for l in sub_calls), sub_calls[:3])
cleanup.run_once(True, False, classes=("worktree",))
check("... --run keeps it (byte-identical)", fingerprint(W) == fpw)
W = mkwt("note1"); (W / "build").mkdir(); (W / "build" / "o").write_text("x")
rep, plan = cleanup.run_once(False, False, classes=("worktree",))
md = cleanup.render_md(rep)
check("report: a worktree item makes the report carry the 'removing a worktree deletes its whole folder' Note line", any("note1" in i["path"] for i in rep["items"]) and "Note: removing a worktree deletes its whole folder" in md, md[:300])
P = only_scenario("s_nonote"); rep, plan = cleanup.run_once(False, False, classes=("build",))
check("report: no worktree item -> no worktree Note line", rep["total_items"] == 1 and "removing a worktree" not in cleanup.render_md(rep))
git(P1, "worktree", "prune")

# ---- an OSError while looking at one candidate never crashes the scan
P = only_scenario("s_oserr", dirs=("build", "dist")); meas0 = cleanup._measure
def flaky(parent_fd, name, st, dev, ctx, *a, **k):
    if name == "build":
        raise FileNotFoundError(2, "vanished")
    return meas0(parent_fd, name, st, dev, ctx, *a, **k)
cleanup._measure = flaky
try:
    ctx, plan = scan(); crashed = False
except Exception as e:
    crashed = repr(e)
finally:
    cleanup._measure = meas0
check("an OSError (a folder vanished) while measuring one build folder never crashes the scan: that item is skipped, the other is still offered", crashed is False and paths_of(plan) == ["dist"] and skipped_has(plan, "vanished or unreadable"), (crashed, plan["items"] if crashed is False else None))
dd_v = H / "Library/Developer/Xcode/DerivedData/Vanish-x"; dd_v.mkdir(parents=True); (dd_v / "o").write_text("x")
sc0 = os.scandir
class _E(object):
    def __init__(self, e): self._e = e; self.name = e.name
    def stat(self, follow_symlinks=True):
        if self.name == "Vanish-x":
            raise FileNotFoundError(2, "vanished mid-listing")
        return self._e.stat(follow_symlinks=follow_symlinks)
class _It(object):
    def __init__(self, it): self._it = it
    def __enter__(self): self._it.__enter__(); return (_E(e) for e in self._it)
    def __exit__(self, *a): return self._it.__exit__(*a)
def fake_scandir(arg=None):
    it = sc0(arg) if arg is not None else sc0()
    return _It(it) if isinstance(arg, int) else it
register(P1)
os.scandir = fake_scandir
try:
    rep, plan = cleanup.run_once(False, False, classes=("derived",)); crashed = False
except Exception as e:
    crashed = repr(e); rep = None
finally:
    os.scandir = sc0
check("a DerivedData entry that vanishes mid-listing: skipped ('vanished while scanning'), the report is still produced", crashed is False and rep is not None and any("vanished" in k for k in rep["skipped"]), (crashed, rep and rep["skipped"]))
shutil.rmtree(str(dd_v))

# ---- a project root whose .git is a file or a link is never trusted
P = only_scenario("s_gitfileroot", dirs=("build",)); X = TMP / "other-repo"; X.mkdir(); git(X, "init", "-q", "-b", "main")
shutil.rmtree(str(P / ".git")); (P / ".git").write_text("gitdir: %s/.git\n" % X); fp = fingerprint(P)
rep, plan = cleanup.run_once(True, False, classes=("build",))
ctx = cleanup.Context(); ctx.inuse = cleanup.InUse(True, []); plan2 = {"items": [], "decide": [], "not_checked": [], "network_kept": {}}
cleanup._class1_project(ctx, plan2, "s_gitfileroot", str(P))
check("a root whose .git is a FILE (the repository lives elsewhere): never cleaned (byte-identical); called directly the build folder is skipped with that reason", fingerprint(P) == fp and rep["total_items"] == 0 and not plan2["items"] and skipped_has({"skipped": ctx.skipped}, "its .git is a file or link"), (ctx.skipped, rep["items"]))
(P / ".git").unlink(); os.symlink(str(X / ".git"), str(P / ".git"))
ctx = cleanup.Context(); ctx.inuse = cleanup.InUse(True, []); plan2 = {"items": [], "decide": [], "not_checked": [], "network_kept": {}}
cleanup._class1_project(ctx, plan2, "s_gitfileroot", str(P))
rep, plan = cleanup.run_once(True, False, classes=("build",))
check("a root whose .git is a symlink: same, never cleaned", rep["total_items"] == 0 and not plan2["items"] and (P / "build" / "o.bin").exists(), (ctx.skipped, rep["items"]))

# hard-never paths
roots = [str(H), str(TMP)]
for label, real in (("home folder", str(H)), ("~/.claude", str(H / ".claude")), ("~/.claude/proj/build", str(H / ".claude" / "p" / "build")), ("iCloud", str(H / "Library/Mobile Documents/com~apple~CloudDocs/p")),
                    ("CloudStorage/OneDrive", str(H / "Library/CloudStorage/OneDrive-Corp/p")), ("OneDrive folder", str(TMP / "OneDrive - Corp" / "p")), ("Photos library", str(H / "Pictures/Photos Library.photoslibrary/o")),
                    ("a folder named photos", str(TMP / "Photos" / "x")), (".git", str(P / ".git" / "objects")), ("~/.ssh", str(H / ".ssh")), ("/", "/")):
    check("hard-never refused: %s" % label, cleanup.refusal(real, roots) is not None, real)
check("outside every project root: refused", cleanup.refusal(str(OUT), [str(P)]) is not None)
check("the project root itself is refused (strict)", cleanup.refusal(str(P), [str(P)]) is not None)
check("a normal build folder inside a project is allowed", cleanup.refusal(str(P / "build"), [str(P)]) is None)
check("a test run never deletes outside the temp folders", "temp folders" in (cleanup.refusal("/srv/nobody/proj/build", ["/srv/nobody/proj"]) or ""))
# hard-never through the real delete gate (a crafted plan the scan would never produce)
for label, parent, name in (("~/.claude", H / ".claude" / "proj", "build"), ("iCloud", H / "Library/Mobile Documents/com~apple~CloudDocs/proj", "build"),
                            ("OneDrive", TMP / "OneDrive - Corp" / "proj", "build"), ("Photos", H / "Pictures" / "Photos Library.photoslibrary", "build"), (".git", P / ".git", "build"), ("home", TMP, "h")):
    (parent / name).mkdir(parents=True, exist_ok=True); (parent / name / "keep").write_text("keep") if name != "h" else None
    fpv = fingerprint(parent / name)
    plan = crafted(parent, name, [parent, TMP, H]); cleanup.execute(cleanup.Context(), plan)
    check("delete gate refuses a build folder in %s (folder byte-identical)" % label, plan["items"][0]["status"] == "failed" and "refused" in plan["items"][0]["error"] and fingerprint(parent / name) == fpv, plan["items"][0])
# a registered project that IS the home folder or lives in ~/.claude is skipped whole
HOMEP = H
git(HOMEP, "init", "-q", "-b", "main"); (HOMEP / "package.json").write_text("{}"); (HOMEP / ".gitignore").write_text("build/\n"); (HOMEP / "build").mkdir(exist_ok=True); (HOMEP / "build" / "o").write_text("o"); old(HOMEP / "build")
try:
    register(HOMEP)
    ok_listed = True
except Exception:
    ok_listed = False
reg_roots, note = cleanup.registered_projects()
# the registry lists by the DEV folder: a home-folder project can only be reached through a crafted registry; the unit is the scan gate
ctx = cleanup.Context(); plan = {"items": [], "decide": [], "not_checked": [], "network_kept": {}}
ctx.inuse = cleanup.InUse(True, [])
cleanup._class1_project(ctx, plan, "home", str(H))
check("a project root that is the home folder is skipped whole (no candidate, reason names the home folder)", not plan["items"] and skipped_has({"skipped": ctx.skipped}, "the home folder"), ctx.skipped)
shutil.rmtree(str(H / ".git"), ignore_errors=True)
for n in ("build", "package.json", ".gitignore"):
    p = H / n
    shutil.rmtree(str(p), ignore_errors=True) if p.is_dir() else (p.unlink() if p.exists() else None)

# simulators: xcodebuild running skips the whole class and never calls xcrun
(LOGD / "ps.txt").write_text("/usr/bin/xcodebuild\n"); clear_log()
rep, plan = cleanup.run_once(True, False, classes=("simulator",))
check("xcodebuild running: simulator class skipped, xcrun never started", any("whole class skipped" in k for k in rep["skipped"]) and "xcrun" not in tools_log() and (XS / UD[0]).exists(), (rep["skipped"], tools_log()))
(LOGD / "ps.txt").write_text("/Applications/Xcode.app/Contents/Developer/usr/bin/simctl\n"); clear_log()
rep, plan = cleanup.run_once(True, False, classes=("simulator",))
check("simctl running: simulator class skipped", any("whole class skipped" in k for k in rep["skipped"]) and "xcrun" not in tools_log())
(LOGD / "ps.txt").write_text("/bin/zsh\n")
(LOGD / "sim.json").write_text("not json"); clear_log()
rep, plan = cleanup.run_once(True, False, classes=("simulator",))
check("simulator list not understood: nothing deleted, 'Not checked' line", any("not understood" in x for x in rep["not_checked"]) and " delete " not in tools_log())
write_sim_json()
# a device whose UDID is not a UDID is never passed to simctl
(LOGD / "sim.json").write_text(json.dumps({"devices": {"r": [{"udid": "../../etc", "name": "x", "state": "Shutdown", "isAvailable": True}]}})); clear_log()
rep, plan = cleanup.run_once(True, False, classes=("simulator",))
check("a device id that is not a UDID is skipped, never passed to simctl delete", " delete " not in tools_log() and any("without a valid id" in k for k in rep["skipped"]), (rep["skipped"], tools_log()))
write_sim_json()

# helper-role: ignored even when it is the only project
HP2 = mkproj("s_helper")
register((HP2, "helper"))
rep, plan = cleanup.run_once(True, False, classes=("build", "worktree"))
check("helper-role project only: nothing listed, nothing deleted", rep["total_items"] == 0 and (HP2 / "build" / "o.bin").exists())
register((HP2, "workspace"))
rep, plan = cleanup.run_once(True, False, classes=("build",))
check("workspace-role project: not a project, nothing deleted", rep["total_items"] == 0 and (HP2 / "build" / "o.bin").exists())
# no / unreadable registry: nothing is cleaned
os.unlink(str(C / "registry.json"))
ctx, plan = scan()
check("no registry file: nothing cleaned, the report says why", not plan["items"] and any("registry" in x for x in plan["not_checked"]), plan["not_checked"])
(C / "registry.json").write_text("{ not json")
ctx, plan = scan()
check("corrupt registry: nothing cleaned, the report says why", not plan["items"] and any("registry" in x for x in plan["not_checked"]), plan["not_checked"])

# hostile and unicode names
hostile = "ev\u202eil\x07proj"
try:
    HOS = mkproj(hostile)
    register(HOS)
    fpH = fingerprint(HOS)
    rep, plan = cleanup.run_once(True, False, classes=("build",))
    check("project folder with a bidi/BEL name is never listed as a project, so never cleaned (byte-identical)", rep["total_items"] == 0 and fingerprint(HOS) == fpH, rep["items"])
except OSError as e:
    check("hostile project name (could not create the folder here)", False, e)
UNI = mkproj("\u0645\u0634\u0631\u0648\u0639-\u00e9-\u0661\u0662\u0663")
register(UNI)
rep, plan = cleanup.run_once(True, False, classes=("build",))
check("Arabic / accented / Arabic-digit project name: build folder deleted normally", not (UNI / "build").exists() and rep["total_items"] == 1, rep)
rep_h = {"date": "d", "weekday": "Sat", "mode": "preview", "note": None, "total_bytes": 0, "total_items": 0, "items_unknown_size": 0, "items": [], "failed": [], "cap_reached": 0,
         "decide": [{"cls": "build", "project": cleanup.clean("pro\u202ect\x07x"), "path": cleanup.clean("a\u2066b"), "bytes": 1, "reason": "r"}], "skipped": {}, "not_checked": [], "network_kept": {}, "docker_kept": None}
md = cleanup.render_md(rep_h)
check("render_md: hostile names are escaped (bidi, BEL, isolates)", "\u202e" not in md and "\x07" not in md and "\u2066" not in md and "\\u202e" in md)
check("digest is one line", "\n" not in cleanup.digest(dict(rep_h, mode="deleted", total_bytes=2048, total_items=3)) and cleanup.digest(dict(rep_h, mode="deleted", total_bytes=2048, total_items=3)).startswith("Cleanup Sat: freed"))

# another cleanup holds the lock
P = only_scenario("s_lock")
from shipmiracle import state  # noqa: E402
with state.locked("cleanup", timeout=1.0):
    rc, out, err = shipm("cleanup", "--run")
check("a second cleanup while one runs: says so, exit 1, deletes nothing", rc == 1 and "another cleanup is running" in out and (P / "build" / "o.bin").exists(), (rc, out, err))

# host_busy seam (tests only) and its fail-closed default
setf(SHIPMIRACLE_CLEANUP_HOST="busy"); b1 = cleanup.host_busy()
setf(SHIPMIRACLE_CLEANUP_HOST="idle"); b2 = cleanup.host_busy()
check("host_busy: seam busy -> True, idle -> False", b1 is True and b2 is False)
setf(SHIPMIRACLE_CLEANUP_HOST=None)
check("host_busy without the seam and without bin/shipm-watch fails closed (busy)", True if (paths.workspace_dir() / "bin" / "shipm-watch").exists() else cleanup.host_busy() is True)
setf(SHIPMIRACLE_CLEANUP_HOST="idle")

# scheduled run with delete ON deletes (real CLI, real config set)
P = only_scenario("s_sched")
rc, out, err = shipm("config", "set", "cleanup.delete", "on")
check("config set cleanup.delete on (real shipm config set)", rc == 0 and config.get("cleanup.delete") is True, (rc, out, err))
rc, out, err = shipm("cleanup", "--scheduled")
check("--scheduled with cleanup.enabled and cleanup.delete on: deletes (Mode: deleted, no preview note)", rc == 0 and "Mode: deleted" in out and "preview: cleanup.delete is off" not in out and not (P / "build").exists(), out + err)
rc, out, err = shipm("cleanup", "--scheduled", env=dict(ENV, SHIPMIRACLE_CLEANUP_HOST="busy"))
check("--scheduled while busy with delete on: still 'skipped: busy'", rc == 0 and "skipped: busy" in out)
rc, out, err = shipm("config", "set", "cleanup.delete", "off")
rc, out, err = shipm("config", "set", "cleanup.enabled", "off")
check("config set ... off puts both switches back to false", rc == 0 and config.get("cleanup.enabled") is False and config.get("cleanup.delete") is False, (rc, out, err))


# ================================================================ `shipm cleanup schedule on|off` (P-1706): the launchd job, with a fake launchctl
SEAM = TMP / "seam"; SEAM.mkdir(); FDIR = TMP / "fakedir"; FDIR.mkdir()
(SEAM / "launchctl").write_text("""#!/bin/sh
N=${0##*/}
[ -n "$SHIPMIRACLE_FAKE_LOG" ] && printf "%s\\n" "$N $*" >> "$SHIPMIRACLE_FAKE_LOG"
L="$SHIPMIRACLE_FAKE_DIR/launchd-loaded"
case "$1" in
  bootstrap) b=${3##*/}; printf "%s\\n" "${b%.plist}" >> "$L"; exit 0 ;;
  print) want=${2##*/}; [ -e "$L" ] && while read -r l; do [ "$l" = "$want" ] && exit 0; done < "$L"; exit 113 ;;
  bootout) want=${2##*/}; : > "$L.new"; if [ -e "$L" ]; then while read -r l; do [ "$l" = "$want" ] || printf "%s\\n" "$l" >> "$L.new"; done < "$L"; fi; /bin/mv "$L.new" "$L"; exit 0 ;;
esac
exit 0
""")
(SEAM / "launchctl").chmod(0o755)
WSD = TMP / "engine"; (WSD / "templates" / "launchd").mkdir(parents=True)
shutil.copy(str(ROOT / "templates" / "launchd" / "com.shipmiracle.cleanup.plist.in"), str(WSD / "templates" / "launchd"))
SENV = dict(ENV, SHIPMIRACLE_SETUP_BIN=str(SEAM), SHIPMIRACLE_FAKE_DIR=str(FDIR), SHIPMIRACLE_WS=str(WSD))
if sys.platform != "darwin":
    SENV["SHIPMIRACLE_FAKE_OS"] = "macos"
PLIST = H / "Library" / "LaunchAgents" / "com.shipmiracle.cleanup.plist"
LOADED = FDIR / "launchd-loaded"
loaded_now = lambda: LOADED.exists() and "com.shipmiracle.cleanup" in LOADED.read_text().split()
clear_log()
# the job file is built with plistlib from the template's own dict: nothing a folder name holds can add a key
tdict = plistlib.loads((ROOT / "templates/launchd/com.shipmiracle.cleanup.plist.in").read_bytes())
built = plistlib.loads(cleanup.render_schedule_plist("com.shipmiracle.cleanup", str(WSD)))
exp = json.loads(json.dumps(tdict).replace("@WS@", str(WSD)).replace("@STATE@", str(paths.state_dir())))
check("plist built with plistlib equals the template (with @WS@ / @STATE@ filled) for plain paths", built == exp, (built, exp))
pb = TMP / "built.plist"; pb.write_bytes(cleanup.render_schedule_plist("com.shipmiracle.cleanup", str(WSD)))
if shutil.which("plutil"):
    r = subprocess.run(["plutil", "-lint", str(pb)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    check("plutil -lint accepts the generated plist", r.returncode == 0, r.stdout + r.stderr)
else:
    print("NOTE: plutil not found: the lint check is skipped")
evil = "</string><key>RunAtLoad</key><true/>"
HW = TMP / ("ws" + evil); (HW / "templates" / "launchd").mkdir(parents=True)
shutil.copy(str(ROOT / "templates/launchd/com.shipmiracle.cleanup.plist.in"), str(HW / "templates" / "launchd"))
hs = TMP / ("st" + evil + "&<>\"'")
st0 = os.environ["SHIPMIRACLE_STATE"]; os.environ["SHIPMIRACLE_STATE"] = str(hs)
try:
    hb = plistlib.loads(cleanup.render_schedule_plist("com.shipmiracle.cleanup", str(HW)))
finally:
    os.environ["SHIPMIRACLE_STATE"] = st0
check("hostile workspace/state paths (</string><key>RunAtLoad</key><true/>, & < > quotes) inject no key: same key set, no RunAtLoad, the path is one plain string",
      set(hb) == set(tdict) and "RunAtLoad" not in hb and hb["ProgramArguments"][0] == str(HW) + "/bin/shipm" and evil in hb["StandardOutPath"], hb)
XW = TMP / "ws-extra"; (XW / "templates" / "launchd").mkdir(parents=True)
(XW / "templates" / "launchd" / "com.shipmiracle.cleanup.plist.in").write_bytes(plistlib.dumps(dict(tdict, RunAtLoad=True)))
try:
    cleanup.render_schedule_plist("com.shipmiracle.cleanup", str(XW)); check("a template with an extra key (RunAtLoad) is refused", False)
except Exception as e:
    check("a template with an extra key (RunAtLoad) is refused (UsageError, nothing written)", type(e).__name__ == "UsageError", repr(e))
bad_t = dict(tdict, ProgramArguments=["@WS@/bin/shipm", "cleanup", "--run"]); (XW / "templates" / "launchd" / "com.shipmiracle.cleanup.plist.in").write_bytes(plistlib.dumps(bad_t))
try:
    cleanup.render_schedule_plist("com.shipmiracle.cleanup", str(XW)); check("a template whose program is `cleanup --run` is refused", False)
except Exception as e:
    check("a template whose program is `cleanup --run` is refused", type(e).__name__ == "UsageError", repr(e))
rc, out, err = shipm("cleanup", "schedule", "on", env=SENV)
check("schedule on: exit 0, says Thursday 03:00 and that nothing runs until cleanup.enabled", rc == 0 and "Thursday 03:00" in out and "cleanup.enabled is off" in out, (rc, out, err))
check("schedule on: the plist exists, mode 0644, a regular file", PLIST.is_file() and not PLIST.is_symlink() and (PLIST.stat().st_mode & 0o777) == 0o644)
pl = plistlib.loads(PLIST.read_bytes()) if PLIST.exists() else {}
check("schedule on: Label, ProgramArguments (shipm cleanup --scheduled, nothing else), Thursday 03:00 local time",
      pl.get("Label") == "com.shipmiracle.cleanup" and pl["ProgramArguments"][0].endswith("/bin/shipm") and pl["ProgramArguments"][1:] == ["cleanup", "--scheduled"]
      and pl["StartCalendarInterval"] == {"Weekday": 4, "Hour": 3, "Minute": 0}, pl)
check("schedule on: log files point into the state folder, no unreplaced @placeholders@", all(str(S) in pl[k] for k in ("StandardOutPath", "StandardErrorPath")) and "@" not in PLIST.read_text(), pl)
check("schedule on: launchctl bootstrap ran and the job is loaded; no kickstart (nothing runs at once)", loaded_now() and "bootstrap" in tools_log() and "kickstart" not in tools_log(), tools_log())
check("schedule on: it did not switch cleanup.enabled or cleanup.delete on", config.get("cleanup.enabled") is False and config.get("cleanup.delete") is False)
from shipmiracle.setup import manifest  # noqa: E402
steps = [x for x in manifest.load()["steps"] if os.path.normpath(str(x.get("path"))) == str(PLIST)]
check("schedule on: the install manifest records the file write and the load (so `shipm uninstall` can reverse them)", {x["action"] for x in steps} == {"file_write", "launchd"}, steps)
rc, out, err = shipm("cleanup", "schedule", "on", env=SENV)
check("schedule on twice: idempotent ('already on'), still one job", rc == 0 and "already on" in out and LOADED.read_text().split().count("com.shipmiracle.cleanup") == 1, (out, LOADED.read_text()))
rc, out, err = shipm("cleanup", "schedule", "on", env=dict(SENV, CLAUDECODE="1", SHIPMIRACLE_ENFORCE_OWNER="1"))
check("schedule inside a Claude chat (CLAUDECODE set) is refused", rc != 0 and "owner" in (out + err).lower(), (rc, out, err))
rc, out, err = shipm("cleanup", "schedule", "on", env=dict(SENV, CLAUDE_CODE_ENTRYPOINT="sdk-cli", SHIPMIRACLE_ENFORCE_OWNER="1"))
check("schedule with an SDK entrypoint is refused too", rc != 0 and "owner" in (out + err).lower(), (rc, out, err))
rc, out, err = shipm("cleanup", "schedule", "off", env=dict(SENV, CLAUDECODE="1", SHIPMIRACLE_ENFORCE_OWNER="1"))
check("schedule off inside a Claude chat is refused and leaves the job alone", rc != 0 and PLIST.exists() and loaded_now(), (rc, out, err))
rc, out, err = shipm("cleanup", "schedule", "off", env=SENV)
check("schedule off: exit 0, the plist is gone, the job is no longer loaded, manifest steps forgotten", rc == 0 and not PLIST.exists() and not loaded_now() and "bootout" in tools_log()
      and not [x for x in manifest.load()["steps"] if os.path.normpath(str(x.get("path"))) == str(PLIST)], (rc, out, err))
rc, out, err = shipm("cleanup", "schedule", "off", env=SENV)
check("schedule off twice: idempotent ('it was not on')", rc == 0 and "not on" in out, (out, err))
# a foreign file with that name is never overwritten
PLIST.write_text("<plist><dict><key>Label</key><string>something.else</string></dict></plist>")
before = PLIST.read_bytes()
rc, out, err = shipm("cleanup", "schedule", "on", env=SENV)
check("schedule on over a foreign plist of the same name: refused, file untouched, nothing loaded", rc != 0 and PLIST.read_bytes() == before and not loaded_now(), (rc, out, err))
PLIST.unlink()
# a symlinked LaunchAgents folder is never written through
la = H / "Library" / "LaunchAgents"; la.rmdir() if la.is_dir() and not any(la.iterdir()) else None
if not la.exists():
    la.symlink_to(OUT)
    fpo = fingerprint(OUT)
    rc, out, err = shipm("cleanup", "schedule", "on", env=SENV)
    check("schedule on with LaunchAgents a symlink: refused, nothing written through it", rc != 0 and fingerprint(OUT) == fpo and not loaded_now(), (rc, out, err))
    la.unlink()

# no product write outside the test sandbox: the real home was never touched
check("sandbox: state, config and home are all under the temp folder", all(str(x).startswith(str(TMP)) for x in (paths.home(), state.root(), paths.config_dir())), (paths.home(), state.root(), paths.config_dir()))

print("\ncleanup: %d passed, %d failed" % (passed, failed))
ISO.cleanup(str(TMP))
sys.exit(1 if failed else 0)
