"""shipm-guard hardening (0.1.4), isolated: (1) the battery checkpoint stages tracked changes plus docs/CHECKPOINT.md only and skips (with a logged reason)
when anything secret-like is staged; (2) a hung pmset does not stall the guard. Temp repos only. Run: python3 tests/guard_checkpoint_test.py"""
import os as _o, sys as _s; _s.path.insert(0, _o.path.dirname(_o.path.abspath(__file__))); import shipmiracle_isolation; shipmiracle_isolation.apply_to_environ()   # test isolation: fresh HOME/SHIPMIRACLE_HOME/CONFIG/STATE unless already temp
import importlib.machinery, importlib.util, json, os, pathlib, subprocess, sys, tempfile, time
tmp = pathlib.Path(tempfile.mkdtemp()); os.environ["SHIPMIRACLE_TEST"] = "1"; STATE = tmp / "state"; STATE.mkdir(); os.environ["SHIPMIRACLE_STATE"] = str(STATE)
os.environ.pop("SHIPMIRACLE_GUARD_FAKE", None)
ws = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_loader("g", importlib.machinery.SourceFileLoader("g", str(ws / "bin/shipm-guard")))
g = importlib.util.module_from_spec(spec); spec.loader.exec_module(g)
GENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
fails = []
ENVF = "." + "env"      # built here so the test text itself holds no secret-looking file name
def check(name, cond, info=""):
    print(("PASS " if cond else "FAIL ") + name, info if not cond else "")
    if not cond: fails.append(name)
def git(d, *a): return subprocess.run(["git", "-C", str(d), *a], capture_output=True, text=True, env=GENV).stdout
def mk(name, tracked=None):
    d = tmp / name; subprocess.run(["git", "init", "-q", "-b", "main", str(d)], env=GENV)
    (d / "a.txt").write_text("x\n")
    for f, t in (tracked or {}).items(): (d / f).write_text(t)
    git(d, "add", "-A"); git(d, "commit", "-q", "-m", "init")
    bare = tmp / (name + ".git"); subprocess.run(["git", "init", "-q", "--bare", str(bare)], env=GENV); git(d, "remote", "add", "origin", str(bare))
    (STATE / f"{name}.json").write_text(json.dumps({"project": name, "path": str(d), "ts": time.time(), "state": "working"}))
    return d, bare
def branches(bare): return [l.strip() for l in git(bare, "branch", "--list", "wip/battery-*").splitlines() if l.strip()]
def clear():
    for f in STATE.glob("*.json"): f.unlink()
S = {"battery_pct": 14}

# 1. untracked secrets are never committed; tracked changes are
d, bare = mk("p1")
(d / "a.txt").write_text("changed\n")
for n in (ENVF, ENVF + ".local", "server.key", "id_ed25519", "new-notes.txt"): (d / n).write_text("v=1\n")
g.checkpoint(S)
b = branches(bare); check("p1: a wip/battery branch was pushed", len(b) == 1, str(b))
files = git(bare, "ls-tree", "-r", "--name-only", b[0]).split() if b else []
check("p1: untracked secret-like files and other untracked files are NOT in the commit",
      bool(files) and not any(f in files for f in (ENVF, ENVF + ".local", "server.key", "id_ed25519", "new-notes.txt")), str(files))
check("p1: the tracked change and docs/CHECKPOINT.md are in it", "docs/CHECKPOINT.md" in files and git(bare, "show", f"{b[0]}:a.txt") == "changed\n", str(files))
check("p1: no temp index left behind", not list((d / ".git").glob("shipmiracle-index-*")))
check("p1: the working tree and HEAD are untouched", (d / ENVF).exists() and git(d, "rev-parse", "--abbrev-ref", "HEAD").strip() == "main")

# 2. a tracked change to a secret-like file: no checkpoint, reason logged
clear()
d, bare = mk("p2", {ENVF: "A=1\n"})
(d / ENVF).write_text("A=2\n"); (d / "a.txt").write_text("changed\n")
g.checkpoint(S)
ev = (STATE / "events.log").read_text() if (STATE / "events.log").exists() else ""
check("p2: a modified tracked secret-like file blocks the checkpoint", branches(bare) == [], str(branches(bare)))
check("p2: events.log says why (and holds no secret value)", "checkpoint skipped for p2" in ev and "secret-like file name" in ev and "A=2" not in ev, ev)
check("p2: no temp index left behind", not list((d / ".git").glob("shipmiracle-index-*")))

# 3. secret text added to a tracked file: no checkpoint
clear()
d, bare = mk("p3")
(d / "a.txt").write_text('pass' + 'word = "hunter2hunter2"\n' + "-----BEGIN " + "RSA PRIVATE KEY-----\n")
g.checkpoint(S)
ev = (STATE / "events.log").read_text()
check("p3: secret-like text in a tracked change blocks the checkpoint", branches(bare) == [] and "checkpoint skipped for p3: secret-like text" in ev, ev)

# 4. a blocked project does not stop the next one
clear()
d4, bare4 = mk("p4"); (d4 / "a.txt").write_text('tok' + 'en = "abcdefghijkl"\n')
d5, bare5 = mk("p5"); (d5 / "a.txt").write_text("fine\n")
g.checkpoint(S)
check("p4 blocked, p5 still checkpointed", branches(bare4) == [] and len(branches(bare5)) == 1, f"{branches(bare4)} {branches(bare5)}")

# 6. review fixes (0.1.4b): binary files, external diff, more token shapes, key rotation, symlink, tracked-only status, temp index cleanup
FAKE_SECRETS = {   # built from pieces: this file holds no real-looking token text
    "openai project key": "sk-" + "proj-" + "A1b2C3d4" * 4, "anthropic key": "sk-" + "ant-" + "api03-" + "Zz9Yy8Xx7Ww6" * 3,
    "github fine-grained": "github_" + "pat_" + "11AAAAAAA0" + "abcdefghijklmnopqrstuv", "github oauth": "gho" + "_" + "a1B2c3D4e5" * 4,
    "stripe live": "sk_" + "live_" + "abcdefgh12345678ijkl", "google key": "AI" + "za" + "SyA-1234567890abcdefghijklmnopqrstu",
    "jwt": "ey" + "JhbGciOiJIUzI1NiJ9" + "." + "ey" + "JzdWIiOiIxMjM0NTY3ODkwIn0" + ".abc",
    "aws secret": "aws_secret_" + "access_key = " + "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
    "unquoted env style": "MY_SERVICE_" + "TOKEN=" + "a1b2c3d4e5f6g7h8", "unquoted password": "DB_" + "PASSWORD: " + "hunter2hunter2xx",
    "json key": '"api_' + 'key": "' + "abcdefghijkl" + '"',
}
for k, v in FAKE_SECRETS.items():
    check(f"pattern catches: {k}", bool(g.CP_SECRET_BODY.search(v)), v[:8])
for ok_line in ("token = self.get_token_value(x)", "KEY = os.environ[name]", "password = input()", "for key in sorted(d):", "sk-learn is a library", "tokenizer = Tokenizer()"):
    check(f"pattern ignores ordinary code: {ok_line}", not g.CP_SECRET_BODY.search(ok_line), ok_line)

clear()
d, bare = mk("p6")
(d / "blob.bin").write_bytes(b"\x00\x01\x02" * 50 + b"\0")
git(d, "add", "-A"); git(d, "commit", "-q", "-m", "bin")
(d / "blob.bin").write_bytes(b"\x00\xff" * 80 + b"\0" + FAKE_SECRETS["anthropic key"].encode() + b"\0")
g.checkpoint(S)
check("a binary file holding a token blocks the checkpoint", branches(bare) == [], str(branches(bare)))
clear()
d, bare = mk("p7"); (d / "blob.bin").write_bytes(b"\x00\x01" * 20); git(d, "add", "-A"); git(d, "commit", "-q", "-m", "bin")
(d / "blob.bin").write_bytes(b"\x00\x02" * 40)
g.checkpoint(S)
check("a harmless binary change is still checkpointed", len(branches(bare)) == 1, str(branches(bare)))

clear()
d, bare = mk("p8")
git(d, "config", "diff.external", "/usr/bin/true"); git(d, "config", "diff.textconv", "/usr/bin/true")
(d / ".gitattributes").write_text("*.txt diff=x\n"); git(d, "config", "diff.x.textconv", "/usr/bin/true")
git(d, "add", "-A"); git(d, "commit", "-q", "-m", "attr")
(d / "a.txt").write_text("API_" + "KEY=" + "abcdefghijklmnop\n")
os.environ["GIT_EXTERNAL_DIFF"] = "/usr/bin/true"
try: g.checkpoint(S)
finally: os.environ.pop("GIT_EXTERNAL_DIFF", None)
check("diff.external / textconv / GIT_EXTERNAL_DIFF do not hide a token", branches(bare) == [], str(branches(bare)))

clear()
hdr = "-----BEGIN " + "RSA PRIVATE" + " KEY-----\n"
d, bare = mk("p9", {"deploy.cfg": hdr + "AAAA\n-----END RSA PRIVATE KEY-----\n"})
(d / "deploy.cfg").write_text(hdr + "BBBB\n-----END RSA PRIVATE KEY-----\n")
g.checkpoint(S)
check("a key rotation (header line unchanged) blocks the checkpoint", branches(bare) == [], str(branches(bare)))

clear()
d, bare = mk("p10"); (d / "docs").mkdir(); victim = tmp / "victim.txt"; victim.write_text("keep me\n")
(d / "docs/CHECKPOINT.md").symlink_to(victim); git(d, "add", "-A"); git(d, "commit", "-q", "-m", "link")
(d / "a.txt").write_text("changed\n")
g.checkpoint(S)
ev = (STATE / "events.log").read_text()
check("a symlinked docs/CHECKPOINT.md is not written through; checkpoint skipped and logged", victim.read_text() == "keep me\n" and branches(bare) == [] and "checkpoint skipped for p10" in ev and "symlink" in ev, ev)

clear()
d, bare = mk("p11"); (d / "a.txt").write_text("changed\n"); (d / "untracked-name-xyz.txt").write_text("u\n")
g.checkpoint(S); b = branches(bare)
cp = git(bare, "show", f"{b[0]}:docs/CHECKPOINT.md") if b else ""
check("CHECKPOINT.md lists tracked changes only (no untracked names)", bool(b) and "a.txt" in cp and "untracked-name-xyz" not in cp, cp)

clear()
d, bare = mk("p12"); (d / "a.txt").write_text("changed\n")
real_run0 = g.subprocess.run
def boom(cmd, *a, **k):
    if "write-tree" in cmd: raise RuntimeError("boom with a value: " + FAKE_SECRETS["jwt"])
    return real_run0(cmd, *a, **k)
g.subprocess.run = boom
try: g.checkpoint(S)
finally: g.subprocess.run = real_run0
ev = (STATE / "events.log").read_text()
check("an exception inside the checkpoint removes the temp index and logs its type only", not list((d / ".git").glob("shipmiracle-index-*")) and "RuntimeError" in ev and "boom" not in ev and "ey" + "J" not in ev, ev[-300:])

# 5. a pmset that hangs: sudo_pmset returns False after the timeout and logs it; a pmset that works still returns True
fakebin = tmp / "fakebin"; fakebin.mkdir()
hang = fakebin / "pmset-hang"; hang.write_text("#!/bin/sh\nsleep 20 &\nsleep 20\n"); hang.chmod(0o755)      # a grandchild too: it must not keep the call waiting
ok = fakebin / "pmset-ok"; ok.write_text("#!/bin/sh\nexit 0\n"); ok.chmod(0o755)
real_run = g.subprocess.run
def via_fake(cmd, *a, **k):          # the test box has no sudo rights: run the fake pmset directly instead of "sudo -n <pmset>"
    if cmd[:2] == ["/usr/bin/sudo", "-n"]: cmd = cmd[2:]
    return real_run(cmd, *a, **k)
g.subprocess.run = via_fake; g.PMSET_TIMEOUT = 2
G = g.Guard()
try:
    g.PMSET = str(hang); t0 = time.time(); r = G.sudo_pmset("-a", "disablesleep", "1"); dt = time.time() - t0
    check("hung pmset: returns False after about the timeout (not 20 s)", r is False and 1.5 < dt < 10, f"{r} {dt:.1f}s")
    check("hung pmset: the timeout is logged", "timed out after 2s" in (STATE / "events.log").read_text())
    g.PMSET = str(ok); check("working pmset: True", G.sudo_pmset("-a", "disablesleep", "1") is True)
    g.PMSET = str(tmp / "missing"); check("pmset that cannot start: False, no exception", G.sudo_pmset("-a", "disablesleep", "1") is False)
finally:
    g.subprocess.run = real_run
# 7. pmset: a timed-out disablesleep is reported as a timeout (not "admin step missing"); cleanup keeps total time under launchd's 20 s
G = g.Guard(); G.disabled = False
class Alive:
    def poll(self): return None
G.caff = Alive()
g.subprocess.run = via_fake; g.PMSET = str(hang)
try:
    G.awake(True)
finally:
    g.subprocess.run = real_run
check("timed-out disablesleep: action says timed out, not admin step missing", any("timed out" in a for a in G.log) and not any("admin step missing" in a for a in G.log), str(G.log))
seen = []
def spy(cmd, *a, **k):
    seen.append(k.get("timeout")); return subprocess.CompletedProcess(cmd, 0)
G = g.Guard(); G.disabled = True; G.lpm_set = True; G.lpm_before = False
g.subprocess.run = spy
try: G.cleanup()
finally: g.subprocess.run = real_run
check("cleanup: every pmset call has a short timeout (total under 20 s)", len(seen) == 2 and all(t is not None and t <= 5 for t in seen), str(seen))
# 8. review round 3: case-insensitive NAME=value / NAME: value, URL credentials, fewer false positives, git-lfs, explicit untracked line, awake messages
PW = "hunter2" * 3
SEC2 = {"ini lowercase": "db_" + "password=" + PW, "yaml colon": "pass" + "word: " + PW, "properties camel": "DbPass" + "word=" + PW,
        "url in env": "DATABASE_" + "URL=postgres://" + "u:hunter2hunter2@db/x", "url alone": "https://" + "user:" + "s3cretpass@host/path",
        "lower token yaml": "api_" + "token: " + "abcdefghijklmnop1234"}
for k, v in SEC2.items():
    check(f"pattern catches: {k}", bool(g.CP_SECRET_BODY.search(v)), v[:10])
for ok_line in ("task-runner-for-the-guard-loop", "see PRIVATE KEY handling in the README", "token = self.get_token(x)", "password: str = field(default=None)",
                "api_key = get_api_key_from_environment()", "secret_key = generate_secret_key()", "https://example.com/path:8080/x", "mail me at a@b.c"):
    check(f"pattern ignores: {ok_line}", not g.CP_SECRET_BODY.search(ok_line), ok_line)
check("a PEM header still matches", bool(g.CP_SECRET_BODY.search("-----BEGIN " + "OPENSSH PRIVATE" + " KEY-----")))

clear()
d, bare = mk("p13", {"big.dat": "one\n"}); (d / ".gitattributes").write_text("*.dat filter=lfs diff=lfs merge=lfs -text\n"); git(d, "add", "-A"); git(d, "commit", "-q", "-m", "lfs")
(d / "big.dat").write_text("two\n")
g.checkpoint(S); ev = (STATE / "events.log").read_text()
check("a changed git-lfs file skips the checkpoint with a logged reason", branches(bare) == [] and "checkpoint skipped for p13" in ev and "lfs" in ev.split("checkpoint skipped for p13")[-1], ev[-300:])

clear()
d, bare = mk("p14"); (d / "a.txt").write_text("changed\n"); g.checkpoint(S); b = branches(bare)
cp = git(bare, "show", f"{b[0]}:docs/CHECKPOINT.md") if b else ""
check("CHECKPOINT.md says plainly that untracked (new) files are not included", "Untracked (new) files are NOT included" in cp, cp)

# awake(): each kind of failure says what it was, whatever was warned before
fb2 = tmp / "refuse"; fb2.write_text("#!/bin/sh\nexit 1\n"); fb2.chmod(0o755)
g.subprocess.run = via_fake
try:
    G = g.Guard(); G.disabled = False; G.caff = Alive(); g.PMSET = str(fb2); G.awake(True); first = G.log[:]; G.log.clear()
    g.PMSET = str(hang); G.awake(True); second = G.log[:]
    G = g.Guard(); G.disabled = False; G.caff = Alive(); g.PMSET = str(hang); G.awake(True); third = G.log[:]; G.log.clear()
    g.PMSET = str(fb2); G.awake(True); fourth = G.log[:]
finally:
    g.subprocess.run = real_run
check("refusal first: admin step message; a later timeout still says timed out (not admin step)", any("admin step missing" in a for a in first) and any("timed out" in a for a in second) and not any("admin step" in a for a in second), f"{first} {second}")
check("timeout first, refusal later: each says its own thing", any("timed out" in a for a in third) and not any("admin step" in a for a in third) and any("admin step missing" in a for a in fourth), f"{third} {fourth}")
print(f"{len(fails)} failed" if fails else "all passed"); sys.exit(1 if fails else 0)
