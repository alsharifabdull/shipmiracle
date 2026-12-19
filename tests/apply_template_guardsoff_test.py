#!/usr/bin/env python3
"""bin/apply-template while the guards-off marker exists (19 Dec 2026, owner: "skip hook setup while guards are off"). In a throw-away world (temp HOME, state, config)
a template-based project with its own hooks setting and its own core.hooksPath is refreshed by apply-template: with the marker the project's `hooks` key and
core.hooksPath are left alone (per half: claude / git), everything else is refreshed as before; without the marker the template's hooks and `.githooks` come back.
Run: python3 tests/apply_template_guardsoff_test.py"""
import json, os, shutil, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="apply-goff-")).resolve()
HOME, STATE, CONF, DEV = TMP / "home", TMP / "state", TMP / "cfg", TMP / "dev"
for d in (HOME, STATE, CONF, DEV):
    d.mkdir(parents=True)
ENV = {k: v for k, v in os.environ.items() if not k.startswith(("SHIPMIRACLE_", "CLAUDE")) and k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
ENV.update(SHIPMIRACLE_TEST="1", SHIPMIRACLE_HOME=str(HOME), SHIPMIRACLE_STATE=str(STATE), SHIPMIRACLE_CONFIG=str(CONF), SHIPMIRACLE_DEV=str(DEV), SHIPMIRACLE_WS=str(ROOT), HOME=str(HOME),
           GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")
fails = 0
def check(n, c, info=""):
    global fails
    print(("PASS " if c else "FAIL ") + n + ("" if c else " :: %r" % (info,)))
    if not c:
        fails += 1
def run(*a, cwd=None):
    r = subprocess.run(list(a), env=ENV, capture_output=True, text=True, timeout=120, cwd=cwd)
    return r.returncode, r.stdout + r.stderr
def marker(halves):
    m = STATE / "v1" / "guards-off.json"
    if halves is None:
        m.unlink(missing_ok=True)
    else:
        m.parent.mkdir(parents=True, exist_ok=True); m.write_text(json.dumps({"v": 1, "since": "2026-12-19 01:00", "by": "test", "halves": halves}))
CUSTOM = {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "echo custom"}]}]}
def project(name):
    d = DEV / name
    (d / "docs").mkdir(parents=True); (d / ".claude").mkdir()
    run("git", "init", "-q", "-b", "main", str(d))
    (d / "AGENTS.md").write_text("# rules\n"); (d / "docs" / "STATUS.md").write_text("Updated: 2026-12-19\n")
    (d / ".claude" / "settings.json").write_text(json.dumps({"model": "x", "hooks": CUSTOM}, indent=2) + "\n")
    run("git", "-C", str(d), "config", "core.hooksPath", "/custom/hooks")
    run("git", "-C", str(d), "add", "-A"); run("git", "-C", str(d), "commit", "-q", "-m", "init")
    return d
def state(d):
    s = json.loads((d / ".claude" / "settings.json").read_text())
    return s.get("hooks"), run("git", "-C", str(d), "config", "--get", "core.hooksPath")[1].strip()
APPLY = str(ROOT / "bin" / "apply-template")

d = project("nomarker"); marker(None)
rc, out = run("bash", APPLY, str(d))
hooks, hp = state(d)
check("no marker: the template's hooks come back and core.hooksPath is .githooks (unchanged behaviour)", rc == 0 and hooks != CUSTOM and hp == ".githooks", (rc, hooks, hp, out[-300:]))

d = project("both"); marker(["claude", "git"])
rc, out = run("bash", APPLY, str(d))
hooks, hp = state(d)
check("marker (both halves): the project's own hooks key and core.hooksPath are left alone", rc == 0 and hooks == CUSTOM and hp == "/custom/hooks", (rc, hooks, hp, out[-300:]))
check("marker (both halves): it says so, and still refreshes the rest (docs/memory, roles, standard files)", "left alone" in out and (d / "docs" / "memory" / "MEMORY.md").exists(), out[-400:])

d = project("claudeonly"); marker(["claude"])
rc, out = run("bash", APPLY, str(d))
hooks, hp = state(d)
check("marker (claude half only): hooks key untouched, core.hooksPath still set to .githooks", rc == 0 and hooks == CUSTOM and hp == ".githooks", (rc, hooks, hp, out[-300:]))

d = project("gitonly"); marker(["git"])
rc, out = run("bash", APPLY, str(d))
hooks, hp = state(d)
check("marker (git half only): core.hooksPath untouched, hooks key refreshed from the template", rc == 0 and hooks != CUSTOM and hp == "/custom/hooks", (rc, hooks, hp, out[-300:]))

shutil.rmtree(TMP, ignore_errors=True)
print("\nALL PASS" if not fails else "\n%d FAILED" % fails); sys.exit(1 if fails else 0)
