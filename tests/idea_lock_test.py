"""bin/idea writers under concurrency (0.1.4), sandboxed: temp git projects, temp state. Nothing real is touched. Run: python3 tests/idea_lock_test.py
Several writers at once (the guard's idea nudge, panel buttons, chats) must not lose an idea, collide on a temp file or leave one behind."""
import os as _o, sys as _s; _s.path.insert(0, _o.path.dirname(_o.path.abspath(__file__))); import shipmiracle_isolation; shipmiracle_isolation.apply_to_environ()   # test isolation: fresh HOME/SHIPMIRACLE_HOME/CONFIG/STATE unless already temp
import importlib.machinery, importlib.util, json, os, pathlib, re, subprocess, sys, tempfile, time
ws = pathlib.Path(__file__).resolve().parent.parent
T = pathlib.Path(tempfile.mkdtemp()); HOME = T / "home"; DEV = HOME / "Developer"; STATE = HOME / ".local/state/shipmiracle"; WS = T / "ws"
for d in (DEV, STATE, WS / "config"): d.mkdir(parents=True)
GENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
ENV = dict(GENV, SHIPMIRACLE_HOME=str(HOME), SHIPMIRACLE_DEV=str(DEV), SHIPMIRACLE_STATE=str(STATE), SHIPMIRACLE_WS=str(WS), SHIPMIRACLE_TEST="1")
fails = []
def check(n, c, info=""):
    print(("PASS " if c else "FAIL ") + n, "" if c else info)
    if not c: fails.append(n)
def git(d, *a): return subprocess.run(["git", "-C", str(d), *a], capture_output=True, text=True, env=GENV).stdout
def mk(name):
    d = DEV / name; subprocess.run(["git", "init", "-q", "-b", "main", str(d)], env=GENV); (d / "a.txt").write_text("x\n")
    git(d, "add", "-A"); git(d, "commit", "-q", "-m", "init"); return d
def spawn(*a): return subprocess.Popen([str(ws / "bin/idea"), *a], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=ENV, stdin=subprocess.DEVNULL)

N = 12
p1 = mk("p1"); other = mk("other")
procs = [spawn("-p", "p1", "add", f"concurrent idea number {i}") for i in range(N)]
outs = [(p.communicate()[0], p.returncode) for p in procs]
txt = (p1 / "docs/FEATURE-IDEAS.md").read_text()
ids = re.findall(r"^- \[ \] (F\d+) · ", txt, re.M)
check(f"{N} concurrent adds: all exit 0", all(rc == 0 for _, rc in outs), str(outs))
check(f"{N} concurrent adds: all {N} ideas are in the file, with unique ids", len(ids) == N == len(set(ids)) and all(f"concurrent idea number {i}" in txt for i in range(N)), txt)
check("no temp file left in docs/", sorted(f.name for f in (p1 / "docs").iterdir()) == ["FEATURE-IDEAS.md"], str(list((p1 / "docs").iterdir())))
check("each add was committed (N commits on top of init), tree clean", git(p1, "rev-list", "--count", "HEAD").strip() == str(N + 1) and git(p1, "status", "--porcelain").strip() == "", git(p1, "status", "--porcelain"))
check("the lock file is outside the project", not list(p1.rglob("*.lock")) and (STATE / "locks").is_dir())

# mixed writers on one project: adds, done, verdict at once
procs = [spawn("-p", "p1", "add", f"mixed {i}") for i in range(4)] + [spawn("-p", "p1", "done", "F1"), spawn("-p", "p1", "verdict", "F2", "BUILD LATER")]
rcs = [(p.communicate()[0], p.returncode) for p in procs]
txt = (p1 / "docs/FEATURE-IDEAS.md").read_text()
check("mixed writers: all succeed, nothing lost", all(rc == 0 for _, rc in rcs) and all(f"mixed {i}" in txt for i in range(4)) and "- [x] F1" in txt and "↳ verdict: BUILD LATER" in txt, str(rcs) + txt)

# two moves in opposite directions: no deadlock, nothing lost
spawn("-p", "other", "add", "from other").communicate()
procs = [spawn("-p", "p1", "move", "F3", "--to", "other"), spawn("-p", "other", "move", "F1", "--to", "p1")]
rcs = [(p.communicate(timeout=60)[0], p.returncode) for p in procs]
n1 = (p1 / "docs/FEATURE-IDEAS.md").read_text().count("- [")
n2 = (other / "docs/FEATURE-IDEAS.md").read_text().count("- [")
check("opposite moves: no deadlock, no idea lost (total unchanged)", all(rc == 0 for _, rc in rcs) and n1 + n2 == (N + 4) + 1, f"{rcs} {n1} {n2}")

# idea-prefs.json / idea-ask.json: concurrent snooze / never writers keep every entry
(STATE / "idea-ask.json").write_text(json.dumps({"ts": 1, "expires": 2 ** 31, "projects": [{"name": f"q{i}", "count": 1} for i in range(8)]}))
procs = [spawn("snooze", f"q{i}") for i in range(4)] + [spawn("never", f"q{i}") for i in range(4, 8)]
rcs = [(p.communicate()[0], p.returncode) for p in procs]
prefs = json.loads((STATE / "idea-prefs.json").read_text())
check("concurrent snooze/never: all 8 answers kept in idea-prefs.json", all(rc == 0 for _, rc in rcs) and sorted(prefs["snooze"]) == [f"q{i}" for i in range(4)] and sorted(prefs["never"]) == [f"q{i}" for i in range(4, 8)], str(prefs) + str(rcs))
check("the ask is cleared once every project was answered", not (STATE / "idea-ask.json").exists())
check("no temp file left in the state folder", not [f for f in STATE.iterdir() if f.name.endswith(".tmp")], str(list(STATE.iterdir())))

# bounded wait: a held lock makes the writer give up with a clear message, not hang
loader = importlib.machinery.SourceFileLoader("idea_mod", str(ws / "bin/idea")); spec = importlib.util.spec_from_loader("idea_mod", loader)
os.environ.update({k: v for k, v in ENV.items() if k.startswith("SHIPMIRACLE_")})
m = importlib.util.module_from_spec(spec); loader.exec_module(m)
with m.locked("busy"):
    t0 = time.time()
    try:
        with m.locked("busy", wait=0.5): got = True
    except m.IdeaBusy as e:
        got = False; msg = str(e)
    dt = time.time() - t0
check("held lock: second writer gives up after the wait with IdeaBusy", got is False and 0.4 < dt < 5 and "nothing was written" in msg, f"{got} {dt:.2f}")
with m.locked("busy", wait=0.5): ok = True
check("the lock is free again after the holder left", ok)

# review fixes (0.1.4b): file mode, stale temp files, nudge re-checks prefs under the lock, a busy lock is not a failure
import threading
f = p1 / "docs/FEATURE-IDEAS.md"
check("the ideas file keeps a readable mode (not mkstemp's 0600)", (f.stat().st_mode & 0o777) == 0o644, oct(f.stat().st_mode))
check("the state json files are readable too", ((STATE / "idea-prefs.json").stat().st_mode & 0o777) == 0o644, oct((STATE / "idea-prefs.json").stat().st_mode))
os.chmod(f, 0o664)
stale, fresh = p1 / "docs/.FEATURE-IDEAS.md.stale1.tmp", p1 / "docs/.FEATURE-IDEAS.md.fresh1.tmp"
stale.write_text("x"); fresh.write_text("x"); os.utime(stale, (time.time() - 7200, time.time() - 7200))
spawn("-p", "p1", "add", "after stale").communicate()
check("a stale temp file (over an hour) is removed on the next write, a fresh one is kept", not stale.exists() and fresh.exists(), str(list((p1 / 'docs').iterdir())))
check("an existing file's mode is kept", (f.stat().st_mode & 0o777) == 0o664, oct(f.stat().st_mode))
fresh.unlink()

(WS / "config/ideas.json").write_text(json.dumps({"idle_hours": 0, "owner_idle_s": 100000}))
for fn in ("idea-prefs.json", "idea-ask.json"): (STATE / fn).unlink(missing_ok=True)
(STATE / "guard.json").write_text(json.dumps({"idle_s": 0}))
msgs = []
m.LOCK_WAIT = 10.0
with m.locked("prefs"):
    th = threading.Thread(target=lambda: m.cmd_nudge([], out=msgs.append)); th.start(); time.sleep(1.5)
    (STATE / "idea-prefs.json").write_text(json.dumps({"never": ["p1", "other"]}))        # the owner pressed "never" while the nudge was deciding
th.join(30)
check("nudge re-checks 'never' under the lock: no ask is written", not (STATE / "idea-ask.json").exists() and msgs and "nothing to ask" in msgs[-1], str(msgs))
(STATE / "idea-prefs.json").unlink()
msgs.clear(); m.LOCK_WAIT = 0.5
with m.locked("prefs"):
    try: rc = m.cmd_nudge([], out=msgs.append); raised = None
    except BaseException as e: rc, raised = None, e
check("nudge on a busy lock: returns normally (a job success), says it skipped, writes nothing", raised is None and msgs and "busy" in msgs[-1] and not (STATE / "idea-ask.json").exists(), f"{raised!r} {msgs}")
m.LOCK_WAIT = 10.0
msgs.clear(); m.cmd_nudge([], out=msgs.append)
check("with no lock held the same nudge asks", (STATE / "idea-ask.json").exists() and msgs and msgs[-1].startswith("ask:"), str(msgs))
r = subprocess.run([str(ws / "bin/idea"), "nudge"], capture_output=True, text=True, env=ENV, stdin=subprocess.DEVNULL)
check("the nudge CLI exits 0", r.returncode == 0, r.stdout + r.stderr)

# review fix (0.1.4c): an unwritable lock folder is a clean one-line error, nothing written; the nudge skips like a busy lock
import stat
def env_with_state(st): return dict(ENV, SHIPMIRACLE_STATE=str(st))
S2 = T / "state2"; (S2 / "locks").mkdir(parents=True); os.chmod(S2 / "locks", 0o500)
r = subprocess.run([str(ws / "bin/idea"), "-p", "p1", "add", "must not be written"], capture_output=True, text=True, env=env_with_state(S2), stdin=subprocess.DEVNULL)
check("unwritable locks folder: add exits non-zero with one clean line, no traceback", r.returncode != 0 and "Traceback" not in r.stderr and r.stderr.strip().count("\n") == 0 and "cannot create the lock" in r.stderr and "EACCES" in r.stderr, r.stderr)
check("unwritable locks folder: nothing was written", "must not be written" not in (p1 / "docs/FEATURE-IDEAS.md").read_text() and git(p1, "status", "--porcelain").strip() == "")
RO = T / "ro"; RO.mkdir(); os.chmod(RO, 0o500)
r = subprocess.run([str(ws / "bin/idea"), "-p", "p1", "add", "must not be written"], capture_output=True, text=True, env=env_with_state(RO / "state"), stdin=subprocess.DEVNULL)
check("state folder missing under a read-only parent: same clean error", r.returncode != 0 and "Traceback" not in r.stderr and "cannot create the lock" in r.stderr, r.stderr)
os.environ["SHIPMIRACLE_STATE"] = str(S2); m.STATE = S2
msgs.clear()
try: m.cmd_nudge([], out=msgs.append); raised = None
except BaseException as e: raised = e
check("nudge with an unwritable lock folder: returns normally, says skipped", raised is None and msgs and "skipped" in msgs[-1], f"{raised!r} {msgs}")
os.chmod(S2 / "locks", 0o700); os.chmod(RO, 0o700); m.STATE = STATE

print(f"{len(fails)} failed" if fails else "all passed"); sys.exit(1 if fails else 0)
