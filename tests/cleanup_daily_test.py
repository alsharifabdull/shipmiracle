#!/usr/bin/env python3
"""The weekly cleanup catch-up (0.1.4): `shipm cleanup --catch-up` (hidden flag), `cleanup.catchup_due()` and the Cleanup step of bin/daily. The daily job only catches a MISSED
Thursday run: cleanup off -> "cleanup: off"; not due -> "cleanup: nothing due today"; due -> the scheduled semantics (previews unless cleanup.delete is on too), printed as ONE digest line;
a busy Mac -> "skipped: busy" and nothing recorded; a failing or hung cleanup never fails the daily job. The Cleanup block of bin/daily is cut out of the real script and run in bash
against a stub workspace (stub shipm-watch; `shipm` is the real one). Everything runs in temp folders (tests/shipmiracle_isolation.py); no lab-only file is used.
Run: python3 tests/cleanup_daily_test.py"""
import json, os, pathlib, plistlib, shutil, subprocess, sys, time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
import shipmiracle_isolation as ISO  # noqa: E402

BASE, TMP = ISO.isolated_env(ws=None)
TMP = pathlib.Path(os.path.realpath(TMP))
for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
    BASE.pop(k, None)
NOW0 = time.time()
passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1; print("PASS", name)
    else:
        failed += 1; print("FAIL", name, str(detail)[:500])


# ---------------------------------------------------------------- the real files
DAILY = ROOT / "bin" / "daily"
SRC = DAILY.read_text()
LINES = SRC.splitlines()
i0 = next((k for k, l in enumerate(LINES) if '== Cleanup' in l), None)
i1 = next((k for k, l in enumerate(LINES) if '== Health' in l), None)
check("bin/daily has a Cleanup step, placed after Tidy and before Health", i0 is not None and i1 is not None and i0 < i1 and next(k for k, l in enumerate(LINES) if '== Tidy' in l) < i0, (i0, i1))
BLOCK = "\n".join(LINES[i0:i1]) if i0 is not None and i1 is not None else ""
CODE = "\n".join(l for l in BLOCK.splitlines() if not l.lstrip().startswith("#"))           # the commands, without the comments
check("the Cleanup step calls only `shipm cleanup --catch-up` (never --run, never --scheduled, never a delete itself)", "cleanup --catch-up" in CODE and "--run" not in CODE and "--scheduled" not in CODE and " rm " not in CODE, CODE[-300:])
check("the Cleanup step is fail-soft (|| echo ...) and has the host check and a hard wall clock", "|| echo" in BLOCK and "shipm-watch" in BLOCK and "SHIPMIRACLE_CLEANUP_LIMIT" in BLOCK and "killpg" in BLOCK)
check("bin/daily is valid bash (bash -n)", subprocess.run(["bash", "-n", str(DAILY)]).returncode == 0)
check("the daily header documents the Thursday cleanup catch-up", "cleanup" in SRC.splitlines()[2].lower())

# ---------------------------------------------------------------- is the new product part there?
sys.path.insert(0, str(ROOT))
os.environ.update(BASE)
from shipmiracle import cleanup, config, projects  # noqa: E402
HAVE_FUNC = hasattr(cleanup, "catchup_due")
check("cleanup.catchup_due exists", HAVE_FUNC)
SHIPM = str(ROOT / "bin" / "shipm")


def shipm(args, env, timeout=120):
    r = subprocess.run([sys.executable, SHIPM] + list(args), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=str(TMP), timeout=timeout)
    return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")


r = subprocess.run([sys.executable, SHIPM, "cleanup", "--help"], env=BASE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
check("--catch-up is hidden from `shipm cleanup --help`", b"catch-up" not in r.stdout and b"catch" not in r.stderr and r.returncode == 0, r.stdout[:200])

# ---------------------------------------------------------------- times: a Thursday in the past, local time
def thursday(hh, mm, weeks_back=0):
    t = time.localtime(NOW0)
    day = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 12, 0, 0, 0, 0, -1)) - 86400
    while time.localtime(day).tm_wday != 3:
        day -= 86400
    day -= weeks_back * 7 * 86400
    d = time.localtime(day)
    return time.mktime((d.tm_year, d.tm_mon, d.tm_mday, hh, mm, 0, 0, 0, -1))


THU_0259, THU_0300, THU_1200 = thursday(2, 59), thursday(3, 0), thursday(12, 0)
WED_1200 = THU_1200 - 86400
FRI_0300 = THU_1200 + 15 * 3600
LAST_THU_0300 = thursday(3, 0, 1)
for lbl, t, wd in (("Thursday", THU_1200, 3), ("Wednesday", WED_1200, 2)):
    check("fixture: the %s time really is a %s in local time" % (lbl, lbl), time.localtime(t).tm_wday == wd)


# ---------------------------------------------------------------- one isolated case = fresh config, state, home, project and stub workspace
CASES = [0]


def make_case(enabled=False, delete=False, runs=None, with_project=True):
    CASES[0] += 1
    c = TMP / ("case%d" % CASES[0]); c.mkdir()
    env, _ = ISO.isolated_env(root=str(c))
    for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
        env.pop(k, None)
    ws = c / "ws"; (ws / "bin").mkdir(parents=True)
    (ws / "bin" / "shipm-watch").write_text('#!/bin/sh\nexit ${SHIPMIRACLE_FAKE_WATCH_RC:-0}\n'); (ws / "bin" / "shipm-watch").chmod(0o755)
    (ws / "bin" / "shipm").write_text('#!/bin/sh\n%sexec "%s" "$@"\n' % ('[ -n "$SHIPMIRACLE_FAKE_SHIPM" ] && eval "$SHIPMIRACLE_FAKE_SHIPM"\n', SHIPM)); (ws / "bin" / "shipm").chmod(0o755)
    lsof = c / "fakebin"; lsof.mkdir()
    (lsof / "lsof").write_text("#!/bin/sh\necho p1\necho n/tmp/unrelated\n"); (lsof / "lsof").chmod(0o755)
    env.update(PATH=str(lsof) + ":" + os.environ["PATH"], SHIPMIRACLE_WS=str(ws), SHIPMIRACLE_CLEANUP_HOST="idle",
               SHIPMIRACLE_CLEANUP_SCAN_NOW=repr(NOW0 + 30 * 86400), GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")
    P = None
    if with_project:
        P = c / "dev" / "proj"; P.mkdir(parents=True)
        for a in (["init", "-q", "-b", "main"],):
            subprocess.run(["git", "-C", str(P)] + a, env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        (P / "package.json").write_text("{}"); (P / ".gitignore").write_text("build/\n")
        subprocess.run(["git", "-C", str(P), "add", "."], env=env, check=True, stdout=subprocess.DEVNULL)
        subprocess.run(["git", "-C", str(P), "commit", "-q", "-m", "i"], env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        (P / "build").mkdir(); (P / "build" / "out.bin").write_text("x" * 4000)
        os.environ.update(env)
        reg = {projects.project_id(P): {"role": "project"}}
        (c / "c").mkdir(exist_ok=True)
        (c / "c" / "registry.json").write_text(json.dumps({"v": 1, "projects": reg}))
    for key, val in (("cleanup.enabled", enabled), ("cleanup.delete", delete)):
        if val:
            rc, out, err = shipm(["config", "set", key, "on"], env)
            assert rc == 0, (key, out, err)
    st = c / "s" / "v1" / "cleanup"
    if runs is not None:
        st.mkdir(parents=True, exist_ok=True)
        (st / "runs.json").write_text(json.dumps({"v": 1, "runs": [{"ts": t, "mode": "preview", "bytes": 0, "items": 0, "digest": "Cleanup old"} for t in runs]}))
    return env, c, P


def tree_fp(P):
    import hashlib
    h = hashlib.sha256()
    for dp, dns, fns in os.walk(str(P), followlinks=False):
        dns.sort()
        for n in sorted(dns + fns):
            p = os.path.join(dp, n); st = os.lstat(p)
            h.update(("%s|%o|%d\n" % (os.path.relpath(p, str(P)), st.st_mode, st.st_size)).encode())
    return h.hexdigest()


def daily_block(env, now_epoch, extra=None, limit=None):
    """Run the real Cleanup block of bin/daily in bash against the case's stub workspace; returns (rc, stdout+stderr)."""
    e = dict(env, SHIPMIRACLE_CLEANUP_NOW=repr(now_epoch), SHIPMIRACLE_TEST="1", **(extra or {}))
    if limit is not None:
        e["SHIPMIRACLE_CLEANUP_LIMIT"] = str(limit)
    script = 'set -uo pipefail\nWS="%s"\nSTATE="%s"\n%s\necho "AFTER-BLOCK"\n' % (env["SHIPMIRACLE_WS"], env["SHIPMIRACLE_STATE"], BLOCK)
    r = subprocess.run(["bash", "-c", script], env=e, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=str(TMP), timeout=120)
    return r.returncode, r.stdout.decode("utf-8", "replace")


def body(out):
    """The lines between the step header and the end marker."""
    return [l for l in out.strip().split("\n") if l.strip() and "== Cleanup" not in l and l != "AFTER-BLOCK"]


# ================================================================ catchup_due() (the decision, no side effects)
if HAVE_FUNC:
    env, c, P = make_case(enabled=True, with_project=False)
    os.environ.update(env)
    check("catchup_due: Thursday 12:00, enabled, no run recorded -> due", cleanup.catchup_due(THU_1200) is True)
    check("catchup_due: Thursday 03:00 sharp -> due (the job's own time)", cleanup.catchup_due(THU_0300) is True)
    check("catchup_due: Thursday 02:59 -> not yet due", cleanup.catchup_due(THU_0259) is False)
    check("catchup_due: Wednesday -> not due", cleanup.catchup_due(WED_1200) is False)
    check("catchup_due: Friday 03:00 (the day after) -> not due: only Thursday catches up", cleanup.catchup_due(FRI_0300) is False)
    st = c / "s" / "v1" / "cleanup"; st.mkdir(parents=True, exist_ok=True)
    (st / "runs.json").write_text(json.dumps({"v": 1, "runs": [{"ts": LAST_THU_0300 + 60}]}))
    check("catchup_due: the last run was LAST Thursday (a week missed) -> due", cleanup.catchup_due(THU_1200) is True)
    (st / "runs.json").write_text(json.dumps({"v": 1, "runs": [{"ts": THU_0300 + 60}]}))
    check("catchup_due: a run recorded after this Thursday 03:00 -> not due again", cleanup.catchup_due(THU_1200) is False)
    (st / "runs.json").write_text(json.dumps({"v": 1, "runs": [{"ts": THU_0300 - 60}]}))
    check("catchup_due: a run a minute BEFORE Thursday 03:00 does not count -> due", cleanup.catchup_due(THU_1200) is True)
    (st / "runs.json").write_text("{ not json")
    check("catchup_due: unreadable runs.json counts as no run (due), never a crash", cleanup.catchup_due(THU_1200) is True)
    (st / "runs.json").write_text(json.dumps({"v": 1, "runs": [{"ts": "yesterday"}, {"nope": 1}, "x"]}))
    check("catchup_due: junk entries in runs.json are ignored", cleanup.catchup_due(THU_1200) is True)
    env2, c2, _ = make_case(enabled=False, with_project=False)
    os.environ.update(env2)
    check("catchup_due: cleanup.enabled off -> never due", cleanup.catchup_due(THU_1200) is False)
    os.environ.update(env)
    os.environ["SHIPMIRACLE_CLEANUP_NOW"] = repr(THU_1200)
    check("catchup_due: the SHIPMIRACLE_CLEANUP_NOW test seam sets the clock", cleanup.catchup_due() is True)
    os.environ["SHIPMIRACLE_CLEANUP_NOW"] = "garbage"
    check("catchup_due: an unreadable clock seam falls back to the real clock (no crash)", cleanup.catchup_due() in (True, False))
    os.environ.pop("SHIPMIRACLE_CLEANUP_NOW")

# ================================================================ `shipm cleanup --catch-up` directly
env, c, P = make_case(enabled=False)
fp = tree_fp(P)
rc, out, err = shipm(["cleanup", "--catch-up"], dict(env, SHIPMIRACLE_CLEANUP_NOW=repr(THU_1200)))
check("--catch-up with cleanup.enabled off: one line 'cleanup: off', exit 0, nothing deleted, no report", rc == 0 and out.strip() == "cleanup: off" and tree_fp(P) == fp and not (c / "s/v1/cleanup/last.md").exists(), (rc, out, err))
for bad in (["--catch-up", "--run"], ["--catch-up", "--scheduled"], ["--catch-up", "--last"], ["--catch-up", "--json"], ["--catch-up", "schedule", "on"]):
    rc, out, err = shipm(["cleanup"] + bad, env)
    check("--catch-up stands alone: refused with %s (exit 2, nothing deleted)" % " ".join(bad[1:]), rc == 2 and tree_fp(P) == fp, (rc, out, err))

env, c, P = make_case(enabled=True)
fp = tree_fp(P)
rc, out, err = shipm(["cleanup", "--catch-up"], dict(env, SHIPMIRACLE_CLEANUP_NOW=repr(WED_1200)))
check("--catch-up on a Wednesday: 'cleanup: nothing due today', nothing done", rc == 0 and out.strip() == "cleanup: nothing due today" and tree_fp(P) == fp and not (c / "s/v1/cleanup/last.md").exists(), (rc, out, err))
rc, out, err = shipm(["cleanup", "--catch-up"], dict(env, SHIPMIRACLE_CLEANUP_NOW=repr(THU_0259)))
check("--catch-up on Thursday 02:59: nothing due (the launchd job has not had its turn yet)", rc == 0 and "nothing due today" in out and tree_fp(P) == fp, (out, err))

# ================================================================ the real daily block: every situation
def block_case(label, enabled, delete, now_epoch, runs=None, extra=None, limit=None, with_project=True):
    env, c, P = make_case(enabled=enabled, delete=delete, runs=runs, with_project=with_project)
    fp = tree_fp(P) if P else None
    rc, out = daily_block(env, now_epoch, extra, limit)
    return env, c, P, fp, rc, out


env, c, P, fp, rc, out = block_case("off", False, False, THU_1200)
check("daily, cleanup off: one line 'cleanup: off', the block ends normally, nothing touched", rc == 0 and body(out) == ["cleanup: off"] and "AFTER-BLOCK" in out and tree_fp(P) == fp, (rc, out))
env, c, P, fp, rc, out = block_case("wed", True, True, WED_1200)
check("daily, enabled, a Wednesday: 'cleanup: nothing due today', nothing deleted even with cleanup.delete on", rc == 0 and body(out) == ["cleanup: nothing due today"] and tree_fp(P) == fp, (rc, out))
env, c, P, fp, rc, out = block_case("due-preview", True, False, THU_1200)
b = body(out)
check("daily, Thursday, a week missed, cleanup.delete OFF: exactly one digest line, a PREVIEW, nothing deleted", rc == 0 and len(b) == 1 and b[0].startswith("Cleanup ") and "(preview)" in b[0] and tree_fp(P) == fp and (P / "build" / "out.bin").exists(), (rc, out))
check("daily preview: the report is saved (last.md) and runs.json records the run", (c / "s/v1/cleanup/last.md").is_file() and json.loads((c / "s/v1/cleanup/runs.json").read_text())["runs"], list((c / "s/v1").rglob("*")))
check("daily preview: the digest line shows no file or project names and no absolute path", "build" not in b[0] and "proj" not in b[0] and str(c) not in out and "/" not in b[0], b)
check("daily preview: the report says why it is only a preview", "preview: cleanup.delete is off" in (c / "s/v1/cleanup/last.md").read_text())
rc2, out2 = daily_block(env, THU_1200 + 3600)
check("daily, the same Thursday a second time: 'nothing due today' (one report per week)", rc2 == 0 and body(out2) == ["cleanup: nothing due today"], out2)
env, c, P, fp, rc, out = block_case("due-delete", True, True, THU_1200, runs=[LAST_THU_0300 + 120])
b = body(out)
check("daily, Thursday, last week's run was recorded but this week's missed, cleanup.delete ON: deletes, one 'freed' digest line", rc == 0 and len(b) == 1 and b[0].startswith("Cleanup ") and "freed" in b[0] and "(preview)" not in b[0] and not (P / "build").exists(), (rc, out, (P / "build").exists()))
check("daily delete: an audit line per deletion was written (0600) and last.md says deleted", (c / "s/v1/cleanup/audit.log").is_file() and ((c / "s/v1/cleanup/audit.log").stat().st_mode & 0o777) == 0o600 and "Mode: deleted" in (c / "s/v1/cleanup/last.md").read_text())
env, c, P, fp, rc, out = block_case("ran-already", True, True, THU_1200, runs=[THU_0300 + 300])
check("daily, a run already recorded after this Thursday 03:00 (launchd did it): nothing due, nothing deleted", rc == 0 and body(out) == ["cleanup: nothing due today"] and tree_fp(P) == fp, (rc, out))

# busy Mac: skipped, nothing recorded, the NEXT daily tries again
env, c, P, fp, rc, out = block_case("busy-daily", True, True, THU_1200, extra={"SHIPMIRACLE_FAKE_WATCH_RC": "1"})
check("daily: the Mac is busy (host check exit 1): 'cleanup skipped: the Mac is busy ...', cleanup never started", rc == 0 and any("Mac is busy" in l for l in body(out)) and tree_fp(P) == fp and not (c / "s/v1/cleanup").exists(), (rc, out))
env, c, P, fp, rc, out = block_case("hostfail", True, True, THU_1200, extra={"SHIPMIRACLE_FAKE_WATCH_RC": "2"})
check("daily: the host check itself fails (exit 2): skipped with its exit code, the block still ends normally", rc == 0 and any("host check failed (exit 2)" in l for l in body(out)) and tree_fp(P) == fp and "AFTER-BLOCK" in out, (rc, out))
env, c, P, fp, rc, out = block_case("busy-cleanup", True, True, THU_1200, extra={"SHIPMIRACLE_CLEANUP_HOST": "busy"})
check("catch-up while cleanup's own host check says busy: 'cleanup: skipped: busy', nothing deleted", rc == 0 and body(out) == ["cleanup: skipped: busy"] and tree_fp(P) == fp, (rc, out))
check("a 'skipped: busy' catch-up records nothing (no runs.json, no report)", not (c / "s/v1/cleanup/runs.json").exists() and not (c / "s/v1/cleanup/last.md").exists(), list((c / "s/v1").rglob("*")))
rc3, out3 = daily_block(env, THU_1200 + 3600, extra={"SHIPMIRACLE_CLEANUP_HOST": "idle"})
check("... so the next daily (Mac idle now) does the catch-up", rc3 == 0 and len(body(out3)) == 1 and body(out3)[0].startswith("Cleanup ") and not (P / "build").exists(), out3)

# a failing or hung cleanup never fails the daily job
env, c, P, fp, rc, out = block_case("crash", True, True, THU_1200, extra={"SHIPMIRACLE_FAKE_SHIPM": "exit 7"})
check("a cleanup that crashes (exit 7): the block says so, ends with exit 0, the next step still runs", rc == 0 and any("cleanup catch-up skipped or failed (exit 7)" in l for l in body(out)) and "AFTER-BLOCK" in out, (rc, out))
env, c, P, fp, rc, out = block_case("hung", True, True, THU_1200, extra={"SHIPMIRACLE_FAKE_SHIPM": "exec sleep 30"}, limit=1)
check("a cleanup that hangs is killed at the wall clock (exit 124); the block still ends normally and quickly", rc == 0 and any("cleanup timed out after 1 s" in l for l in body(out)) and any("exit 124" in l for l in body(out)) and "AFTER-BLOCK" in out, (rc, out))
env, c, P = make_case(enabled=True, delete=True)
fp = tree_fp(P)
(c / "c" / "config.json").write_text("{ broken")
rc, out = daily_block(env, THU_1200)
check("a broken config file counts as off (fail closed): nothing deleted, the block ends normally", rc == 0 and tree_fp(P) == fp and "AFTER-BLOCK" in out and (P / "build" / "out.bin").exists(), (rc, out))

# the launchd template the Thursday job comes from
tpl = ROOT / "templates" / "launchd" / "com.shipmiracle.cleanup.plist.in"
check("launchd template exists", tpl.is_file())
if tpl.is_file():
    d = plistlib.loads(tpl.read_text().replace("@WS@", "/ws").replace("@STATE@", "/st").encode())
    check("launchd template: label, `shipm cleanup --scheduled`, Thursday (Weekday 4) 03:00, and it does NOT run at load", d["Label"] == "com.shipmiracle.cleanup" and d["ProgramArguments"][1:] == ["cleanup", "--scheduled"]
          and d["StartCalendarInterval"] == {"Weekday": 4, "Hour": 3, "Minute": 0} and not d.get("RunAtLoad") and not d.get("KeepAlive"), d)
    check("launchd template: logs go into the state folder", d["StandardOutPath"].startswith("/st/") and d["StandardErrorPath"].startswith("/st/"), d)

print("\ncleanup_daily: %d passed, %d failed" % (passed, failed))
ISO.cleanup(str(TMP))
sys.exit(1 if failed else 0)
