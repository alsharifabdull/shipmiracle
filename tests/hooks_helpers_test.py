#!/usr/bin/env python3
"""hooks_helpers_test (H014): the `helpers` hooks mode = only the record-and-remind modules run, the stage tracker runs in shadow semantics, and NOTHING can refuse.
  1  the spec: `shipm hooks spec --mode helpers`, what it registers, and that no module that can refuse is in the helpers set (and the spec/core lists agree)
  2  the config: hooks.dispatcher helpers is accepted, gate.engine playbook with helpers is not, core.mode() keeps helpers on a public install
  3  payloads that DENY under v1 (project isolation: a secret read, Read and Bash; keep_going: an announce-next-step Stop; plan_approval: a Write after a plan; agent_cap: paused agents)
     return NO refusal in helpers mode: in-process (core.run) and through the real hooks/shipm-hook script (exit code and stdout)
  4  defence in depth: a helper module that returns a block, a deny written as plain JSON, an ask: all become a note; an allow-listed module is the only kind that is even called
  5  the dispatcher crash path and the isolation watchdog never answer "deny" in helpers mode (they do in v1)
  6  the stage tracker walks a change request scope -> approve -> do -> verify -> review -> deliver -> learn -> delivered in helpers mode with the flow level `off`,
     gate.engine unset and no flow state; it never refuses; legacy (engine off) and v1 keep their behaviour
  8  docs/owner-steps/helpers-on.sh in the sandbox: dry run changes nothing, a wrong word changes nothing, the right word switches and checks; the config switches refuse playbook next to helpers
  7  `shipm sync --hooks helpers` in the sandbox: the dry run shows the diff, the written settings hold no flow gate and no Stop --slow entry; a second run changes nothing
  9  helpers mode never falls back to the old blocking scripts: core import broken, config file broken, config says v1: the `--helpers` word of the registered command wins
Everything runs in the test isolation set (temp HOME, state, config, workspace, projects folder; SHIPMIRACLE_TEST=1). Run: python3 tests/hooks_helpers_test.py"""
import os as _o, sys as _s; _s.path.insert(0, _o.path.dirname(_o.path.abspath(__file__))); import shipmiracle_isolation; shipmiracle_isolation.apply_to_environ()   # test isolation
import io, json, os, pathlib, re, subprocess, sys, time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
for k in ("SHIPMIRACLE_QUIET", "SHIPMIRACLE_GATE_ENGINE", "SHIPMIRACLE_HOOK_INJECT", "SHIPMIRACLE_HOOK_NO_SPAWN", "SHIPMIRACLE_STAGE_REPLAY", "CLAUDE_PROJECT_DIR",
          "SHIPMIRACLE_FLOW_LEVEL", "SHIPMIRACLE_FLOW_VERDICT", "SHIPMIRACLE_HOOK_NO_LOAD", "SHIPMIRACLE_ISOLATION", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "SHIPMIRACLE_ENFORCE_OWNER"):
    os.environ.pop(k, None)
HOME, STATE, CONF, WS, DEV = (pathlib.Path(os.environ[k]) for k in ("SHIPMIRACLE_HOME", "SHIPMIRACLE_STATE", "SHIPMIRACLE_CONFIG", "SHIPMIRACLE_WS", "SHIPMIRACLE_DEV"))
for d in (HOME, STATE, CONF, WS / "config", DEV):
    d.mkdir(parents=True, exist_ok=True)
(STATE / "health.json").write_text(json.dumps({"ts": time.time(), "chats": {}}))
ENV = dict(os.environ)

from shipmiracle import config  # noqa: E402
from shipmiracle.hooks import core, spec  # noqa: E402
from shipmiracle.hooks import autopilot as _AP  # noqa: E402
_AP._PS_CHAIN_OVERRIDE = ["claude", "zsh", "Terminal"]

fails = 0
n_checks = 0


def check(name, ok, info=""):
    global fails, n_checks
    n_checks += 1
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else " :: " + str(info)[:900]))
    fails += 0 if ok else 1


def set_cfg(**kw):
    (CONF / "config.json").write_text(json.dumps(kw))
    core._FILES.clear()
    config._cache.clear()


def set_level(lv):
    (WS / "config" / "flow.json").write_text(json.dumps({"default": lv, "projects": {}}))


def shipm(*args, env=None, stdin=None):
    r = subprocess.run([sys.executable, str(ROOT / "bin" / "shipm")] + list(args), env=env or ENV, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL if stdin is None else None, input=stdin)
    return r.returncode, r.stdout, r.stderr


BLOCKING = ("flow", "plan_approval", "agent_cap", "keep_going", "autopilot", "guard_hook", "block_secrets", "stop_fast", "stop_tests")      # every module that can block, deny or ask
HELPERS = ("keep_awake", "agent_state", "limit_wait", "plan_capture", "context", "shipmiracle_state", "session_start", "save_plan", "model_switch", "stage")   # written out here on purpose: an independent copy of the set

# ====================================================================== 1. the spec
check("1a helpers is a hooks mode in spec and core", "helpers" in spec.MODES and "helpers" in core.MODES)
check("1b the helper set is exactly the ten record-and-remind modules (core and spec agree, written independently here)", core.HELPER_MODULES == frozenset(HELPERS) and set(spec.HELPER_NAMES) == set(HELPERS), (sorted(core.HELPER_MODULES), spec.HELPER_NAMES))
check("1c no module that can refuse is in the helper set", not (set(BLOCKING) & set(core.HELPER_MODULES)) and not (set(BLOCKING) & set(spec.HELPER_NAMES)), set(BLOCKING) & set(core.HELPER_MODULES))
known = {s.name for sl in core.PIPELINES.values() for s in sl}
check("1d every module of the pipeline table is either a helper or a blocking one (a new module must be sorted into one of the two lists)", known <= set(HELPERS) | set(BLOCKING), known - set(HELPERS) - set(BLOCKING))
built = spec.build("helpers")
rows = spec.entries(built)
evs = [r[0] for r in rows]
check("1e helpers registers one dispatcher entry per event it needs, 10 events + the status line", sorted(set(evs)) == sorted(["UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop", "StopFailure", "SubagentStart", "SubagentStop", "SessionStart", "Notification", "PreModelSwitch"]) and len(evs) == 10, evs)
check("1f every registered command is the dispatcher; no legacy script, no flow gate, no Stop --slow entry", all("shipm-hook" in r[2] and "--slow" not in r[2] and ".sh" not in r[2] and "flow-gate" not in r[2] for r in rows) and "shipm-hook StatusLine" in built["statusLine"]["command"], rows)
check("1g PostToolUse is registered only for ExitPlanMode|Agent|Task (the v1 entry for every tool is not)", [r[1] for r in rows if r[0] == "PostToolUse"] == ["ExitPlanMode|Agent|Task"], rows)
# the registered events cover every helper slot, and every registered event has a helper slot (so nothing is registered for the blocking modules alone)
cov_bad, extra = [], []
for key, slots in core.PIPELINES.items():
    ev = key.split("--")[0]
    for s in slots:
        if s.name not in core.HELPER_MODULES:
            continue
        regs = [r for r in rows if r[0] == ev]
        tools = ["Anything"] if s.matcher == "*" else s.matcher.split("|")
        if ev == "StatusLine":
            continue                                                  # the status line is registered as statusLine, not as a hook event
        if key.endswith("--slow") or not all(any(r[1] in ("-", "*") or re.fullmatch(r[1], t) for r in regs) for t in tools):
            cov_bad.append((key, s.name))
helper_events = {k.split("--")[0] for k, sl in core.PIPELINES.items() for s in sl if s.name in core.HELPER_MODULES}
for r in rows:
    if r[0] not in helper_events:
        extra.append(r)
check("1h every helper module's event and tool is registered", not cov_bad, cov_bad)
check("1i no event is registered that no helper module needs", not extra, extra)
code, out, err = shipm("hooks", "spec", "--mode", "helpers")
lines = [ln.split("\t") for ln in out.splitlines()]
check("1j `shipm hooks spec --mode helpers` prints the same entries", code == 0 and [(a[0], a[1], a[2]) for a in lines if a[0] not in ("statusLine", "env")] == rows, (code, out[:300], err[:200]))
code, out, err = shipm("hooks", "spec", "--mode", "helpers", "--json")
check("1k --json: mode helpers, the same hooks, deny rules untouched", code == 0 and json.loads(out)["mode"] == "helpers" and json.loads(out)["hooks"] == built["hooks"], (code, out[:200], err[:200]))
check("1l legacy and v1 specs are unchanged: 17 script entries / 11 dispatcher entries", len(spec.entries(spec.build("legacy"))) == 17 and len(spec.entries(spec.build("v1"))) == len(spec.V1) == 11, (len(spec.entries(spec.build("legacy"))), len(spec.entries(spec.build("v1")))))
try:
    spec.check_mode("nope")
    check("1m an unknown mode is refused", False)
except Exception as e:
    check("1m an unknown mode is refused, the message names helpers", "helpers" in str(e), e)

# ====================================================================== 2. config and mode
set_cfg(**{"hooks.dispatcher": "helpers"})
check("2a core.mode() is helpers", core.mode() == "helpers")
_real = core._legacy_scripts_present
core._legacy_scripts_present = lambda: False
check("2b on a public install (no legacy scripts) helpers stays helpers (it is not turned into v1 or legacy)", core.mode() == "helpers")
core._legacy_scripts_present = _real
set_cfg(**{"hooks.dispatcher": "v1"})
check("2c v1 is still v1, legacy is still the default", core.mode() == "v1")
set_cfg()
check("2d no config: legacy (v1 on a public install, which has no legacy scripts)", core.mode() == ("legacy" if (ROOT / "hooks" / "plan-approval.sh").exists() else "v1"))
check("2e config accepts hooks.dispatcher helpers", config.SCHEMA["hooks.dispatcher"][0]("Helpers") == "helpers")
try:
    config.SCHEMA["hooks.dispatcher"][0]("everything")
    check("2f an unknown value is still refused", False)
except Exception as e:
    check("2f an unknown value is still refused (message names helpers)", "helpers" in str(e), e)
set_cfg(**{"hooks.dispatcher": "helpers", "gate.engine": "shadow"})
check("2g gate.engine shadow is allowed next to helpers", config.get("gate.engine") == "shadow")
from shipmiracle.setup import onboard  # noqa: E402
set_cfg()
check("2h the sixth quick-setup choice exists, recommends Everything on a fresh machine and Helpers only where the guards are off",
      [q["key"] for q in onboard.questions()][-1] == "prefs.hooks" and onboard.questions()[-1]["default"] == "full", [q["key"] for q in onboard.questions()])
import json as _json  # noqa: E402
from shipmiracle import paths as _paths  # noqa: E402
off = _paths.state_dir() / "v1" / "guards-off.json"       # the marker the guards-off switch writes (the one source of truth since the fix round)
off.parent.mkdir(parents=True, exist_ok=True)
off.write_text(_json.dumps({"v": 1, "since": "2026-12-19 00:00", "by": "test", "halves": ["claude"]}))
check("2i with the guards-off marker the recommendation is Helpers only (and it is only a recommendation: nothing is stored)", onboard.questions()[-1]["default"] == "helpers" and config.get("prefs.hooks", None) is None and config.get("hooks.dispatcher") == "legacy", onboard.questions()[-1])
off.unlink()

# ====================================================================== 3. payloads that deny under v1
(DEV / "alpha").mkdir(exist_ok=True)
(DEV / "beta").mkdir(exist_ok=True)
(DEV / "alpha" / ".env").write_text("TOKEN=1\n")
(DEV / "beta" / "notes.txt").write_text("x\n")
set_level("strict")
PD = str(DEV / "alpha")
TP = pathlib.Path(os.environ["SHIPMIRACLE_STATE"]) / "t.jsonl"
TP.write_text(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "Tests pass. Next I will run the build and then fix the lint errors."}]}}) + "\n")
PAYLOADS = [
    ("isolation: Read of a secret file", "PreToolUse", dict(tool_name="Read", tool_input={"file_path": PD + "/.env"})),
    ("isolation: Bash cat of a secret file", "PreToolUse", dict(tool_name="Bash", tool_input={"command": "cat .env"})),
    ("keep_going: Stop that announces the next step", "Stop", dict(last_assistant_message="Next I will run the build.", transcript_path=str(TP))),
    ("plan_approval: Write while a plan waits for approval", "PreToolUse", dict(tool_name="Write", tool_input={"file_path": PD + "/a.py", "content": "x"}), "plan"),
    ("agent_cap: a new agent while agents are paused", "PreToolUse", dict(tool_name="Agent", tool_input={"subagent_type": "x", "prompt": "y"}), "paused"),
]


def call(event, **kw):
    core._FILES.clear()
    os.environ["CLAUDE_PROJECT_DIR"] = PD
    d = {"hook_event_name": event, "session_id": "s1", "cwd": PD}
    d.update(kw)
    return core.run(event, json.dumps(d).encode())


def refused(out, err, code):
    o = out.decode()
    return code == 2 or '"permissionDecision": "deny"' in o or '"permissionDecision": "ask"' in o or '"decision": "block"' in o or bool(err.strip())


def prep(tag):
    for f in (STATE / "plan-pending.s1", STATE / "agents.paused"):
        if f.exists():
            f.unlink()
    if tag == "plan":
        (STATE / "plan-pending.s1").write_text(str(int(time.time())))
    if tag == "paused":
        (STATE / "agents.paused").write_text("1")


for mode_name in ("v1", "helpers"):
    set_cfg(**{"hooks.dispatcher": mode_name})
    for p in PAYLOADS:
        name, ev, kw = p[0], p[1], p[2]
        prep(p[3] if len(p) > 3 else "")
        out, err, code = call(ev, **kw)
        if mode_name == "v1":
            check("3 control (v1) denies: " + name, refused(out, err, code), (out[:200], err[:100], code))
        else:
            check("3 helpers returns no refusal: " + name, not refused(out, err, code) and code == 0, (out[:300], err[:100], code))
prep("")
# the same payloads through the real script (stdin, exit code, stdout)
SHIM = str(ROOT / "hooks" / "shipm-hook")
env2 = dict(ENV, CLAUDE_PROJECT_DIR=PD)


def shim(event, **kw):
    d = {"hook_event_name": event, "session_id": "s1", "cwd": PD}
    d.update(kw)
    r = subprocess.run([sys.executable, SHIM, event], input=json.dumps(d).encode(), capture_output=True, env=env2, timeout=60)
    return r.stdout, r.stderr, r.returncode


for mode_name in ("v1", "helpers"):
    set_cfg(**{"hooks.dispatcher": mode_name})
    for p in PAYLOADS:
        name, ev, kw = p[0], p[1], p[2]
        prep(p[3] if len(p) > 3 else "")
        out, err, code = shim(ev, **kw)
        if mode_name == "v1":
            check("3s control (v1, real script) denies: " + name, refused(out, err, code), (out[:200], err[:100], code))
        else:
            check("3s helpers (real script) exit 0, no refusal: " + name, not refused(out, err, code) and code == 0, (out[:300], err[:100], code))
prep("")

# ====================================================================== 4. defence in depth
set_cfg(**{"hooks.dispatcher": "helpers"})
R = core.Result
n = core.helpers_note(R(block=True, reason="No.\n", exit_code=2, additional_context="ctx"))
check("4a a block becomes a note: block off, exit 0, reason kept as text", not n.block and n.exit_code == 0 and n.additional_context == "ctx " + core.HELPERS_NOTE + "No." and n.reason == "", n)
n = core.helpers_note(R(plain_stdout=json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask", "permissionDecisionReason": "Sure?"}})))
check("4b an `ask` written as JSON into plain_stdout becomes a note and the JSON is dropped", not n.block and n.plain_stdout == "" and "Sure?" in n.additional_context, n)
n = core.helpers_note(R(plain_stdout=json.dumps({"decision": "block", "reason": "Stop it"})))
check("4c a `decision: block` written as plain JSON becomes a note", n.plain_stdout == "" and "Stop it" in n.additional_context, n)
n = core.helpers_note(R(plain_stdout="plain text", system_message="m"))
check("4d a result without a refusal is returned unchanged", n.plain_stdout == "plain text" and n.system_message == "m" and not n.additional_context)
check("4e a plain text that only starts with a brace is not touched", core.helpers_note(R(plain_stdout="{not json")).plain_stdout == "{not json")
slot = next(s for s in core.PIPELINES["PreToolUse"] if s.name == "keep_awake")
core._load(slot, "PreToolUse")
saved = slot.fn
slot.fn = lambda ctx: R(block=True, reason="a helper that refuses", exit_code=2)
out, err, code = call("PreToolUse", tool_name="Read", tool_input={"file_path": PD + "/x.txt"})
check("4f a helper module that returns a block (injected) gives a note, never a deny", not refused(out, err, code) and b"a helper that refuses" in out and b"nothing is refused" in out, (out, err, code))
out, err, code = call("Stop", last_assistant_message="x")
slot.fn = saved
ran = []
for key, sl in core.PIPELINES.items():
    for s in sl:
        if s.name in BLOCKING:
            s.fn = (lambda nm: (lambda ctx: ran.append(nm) or R(block=True, reason="blocked by " + nm)))(s.name)
saved_fns = {}
for ev_, tool_, kw_ in (("UserPromptSubmit", "", dict(prompt="hello")), ("PreToolUse", "Bash", dict(tool_name="Bash", tool_input={"command": "ls"})), ("Stop", "", dict(last_assistant_message="x")),
                        ("PostToolUse", "Edit", dict(tool_name="Edit", tool_input={"file_path": PD + "/a"})), ("SubagentStop", "", dict(agent_id="a1", agent_type="x"))):
    out, err, code = call(ev_, **kw_)
    check("4g helpers: no blocking module is called for %s %s (every one of them is rigged to block)" % (ev_, tool_), not ran and not refused(out, err, code), (ran, out[:200]))
set_cfg(**{"hooks.dispatcher": "v1"})
out, err, code = call("PreToolUse", tool_name="Bash", tool_input={"command": "ls"})
check("4h control: under v1 the same rigged modules ARE called and the call is denied", ran and refused(out, err, code), (ran, out[:200]))
for s in [s for sl in core.PIPELINES.values() for s in sl if s.name in BLOCKING]:
    s.fn = None

# ====================================================================== 5. crash path and watchdog
class _Out:
    def __init__(self):
        self.buffer = io.BytesIO()


def main_with(mode_name, event="PreToolUse", payload=None):
    """core.main in this process with run() crashing: (stdout bytes, exit code)."""
    set_cfg(**{"hooks.dispatcher": mode_name})
    real_run, real_stdin, real_stdout, real_stderr = core.run, sys.stdin, sys.stdout, sys.stderr
    core.run = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
    sys.stdin = type("I", (), {"buffer": io.BytesIO(json.dumps(payload or {"hook_event_name": event, "session_id": "s1", "cwd": PD, "tool_name": "Bash", "tool_input": {"command": "ls"}}).encode())})()
    sys.stdout, sys.stderr = _Out(), _Out()
    os.environ["CLAUDE_PROJECT_DIR"] = PD
    timers, real_wd = [], core._outer_watchdog
    core._outer_watchdog = lambda ctx: timers.append(real_wd(ctx)) or timers[-1]       # the real watchdog is armed (v1); it is cancelled here so it cannot fire later in this process
    try:
        rc = core.main([event])
        return sys.stdout.buffer.getvalue(), rc
    finally:
        for t in timers:
            if t is not None:
                t.cancel()
        core._outer_watchdog = real_wd
        core.run, sys.stdin, sys.stdout, sys.stderr = real_run, real_stdin, real_stdout, real_stderr


out, rc = main_with("v1")
check("5a control: a crash of the dispatcher at strict isolation answers deny under v1", b'"permissionDecision": "deny"' in out, out)
out, rc = main_with("helpers")
check("5b helpers: the same crash answers nothing and exits 0", out == b"" and rc == 0, (out, rc))
armed = []
_real_wd = core._outer_watchdog
core._outer_watchdog = lambda ctx: armed.append(1)
set_cfg(**{"hooks.dispatcher": "helpers"})
core.main_args = None
main_with("helpers")
check("5c helpers never arms the isolation watchdog (its only answer is deny)", not armed, armed)
main_with("v1")
check("5d control: v1 arms it", armed == [1], armed)
core._outer_watchdog = _real_wd

# ====================================================================== 6. the stage tracker with the flow level off
from shipmiracle.playbook import engine, store, diffstat  # noqa: E402

for _ev, _slots in core.PIPELINES.items():                    # only the gate and the module under test; in helpers mode flow is skipped by the allow-list, which is part of the proof
    core.PIPELINES[_ev] = [s for s in _slots if s.name in ("flow", "stage")]
(HOME / ".gitconfig").write_text("[user]\n name = t\n email = t@example.com\n[init]\n defaultBranch = main\n[commit]\n gpgsign = false\n")
AGENT = "---\nname: {n}\nmodel: {m}\n---\nModel reason: test agent.\nFlow role: {r}\n"
AGENTS = {"solution-architect": ("opus", "plan"), "qa-engineer": ("sonnet", "test"), "backend-engineer": ("sonnet", "build"),
          "independent-reviewer": ("opus", "review"), "product-analyst": ("sonnet", "scope"), "ux-designer": ("sonnet", "design")}
SID = [0]


class P:
    """A temp project under DEV with a team, a trusted playbook and a git history (as in tests/stage_hook_test.py)."""
    def __init__(self, name):
        self.name = name
        self.P = DEV / name
        (self.P / ".claude/agents").mkdir(parents=True)
        (self.P / "src").mkdir()
        for nm, (m, r) in AGENTS.items():
            (self.P / ".claude/agents" / (nm + ".md")).write_text(AGENT.format(n=nm, m=m, r=r))
        (self.P / "src/app.py").write_text("x = 1\n")
        (self.P / "docs").mkdir()
        (self.P / "docs/STATUS.md").write_text("Updated: 2020-01-01\n")
        subprocess.run(["git", "init", "-q", str(self.P)], env=ENV, check=True)
        self.git("add", "-A")
        self.git("commit", "-qm", "init")
        hp = STATE / "health.json"
        h = json.loads(hp.read_text())
        h["ts"] = time.time()
        h["chats"][name] = {"chats": 0}
        hp.write_text(json.dumps(h))
        for k, v in (("type", "software"), ("autopilot", "guided")):
            code, out, err = shipm("playbook", "set", k, v, "--project", name)
            if code != 0:
                raise SystemExit("playbook set %s %s failed: %s %s" % (k, v, out, err))
        SID[0] += 1
        self.sid = "h%d" % SID[0]
        self.n = 0
        self.outs = []

    def git(self, *a):
        return subprocess.run(["git", "-C", str(self.P)] + list(a), env=ENV, capture_output=True, text=True).stdout

    def hk(self, event, **kw):
        core._FILES.clear()
        os.environ["CLAUDE_PROJECT_DIR"] = str(self.P)
        d = {"hook_event_name": event, "session_id": self.sid, "cwd": str(self.P)}
        d.update(kw)
        out, err, code = core.merge(event, core.run_pipeline(core.Ctx(json.dumps(d).encode(), event), event))
        self.outs.append((out, err, code))
        return json.loads(out) if out.strip() else {}

    def sub(self, atype, msg):
        self.n += 1
        return self.hk("SubagentStop", agent_id="a%d" % self.n, agent_type=atype, last_assistant_message=msg)

    def cr(self):
        return engine.active_cr(store.load(str(self.P)))

    def stage(self):
        c = self.cr()
        return c["stage"] if c else None

    def open(self, title="Add a feature", lane="full"):
        pd = str(self.P)
        snap = diffstat.snapshot(pd)
        from shipmiracle.playbook import gate
        rules = gate.stage_rules(pd)

        def fn(work):
            cr, trs = engine.open_cr(work, title, "owner", int(time.time()), lane=lane, base=snap["base"], rules=rules, kind="cli_open")
            store.save_snapshot(pd, cr["id"], snap)
            return cr, trs
        return store.transact(pd, fn)

    def no_refusal(self):
        return all(not refused(*o) for o in self.outs)


def drive(p, expect_track=True):
    """The whole life of one change request, the way an owner's session would produce it. Returns the list of (label, stage) seen."""
    seen = []

    def mark(label):
        seen.append((label, p.stage()))
    p.hk("UserPromptSubmit", prompt="hello")
    p.open()
    mark("CR opened (shipm cr open)")
    p.sub("solution-architect", "Plan: do the thing.")
    mark("planner stop")
    p.hk("PostToolUse", tool_name="ExitPlanMode", tool_input={"plan": "# Add a feature\nstep 1"}, tool_response={})
    mark("plan presented")
    p.hk("UserPromptSubmit", prompt="approved, go")
    mark("owner approves")
    (p.P / "src/app.py").write_text("".join("y%d = %d\n" % (i, i) for i in range(3)))
    p.sub("backend-engineer", "Built.")
    mark("build stop")
    p.sub("qa-engineer", "Verdict: PASS\nEvidence: `pytest` -> 214 passed, 0 failed\nNot verified: none")
    mark("QA PASS")
    p.sub("independent-reviewer", "Verdict: ACCEPT\nLens: correctness\nEvidence: read the diff")
    mark("review ACCEPT")
    p.git("add", "-A")
    p.git("commit", "-qm", "CR-001: feature")
    p.hk("Stop", last_assistant_message="All committed.")
    mark("committed + Stop")
    (p.P / "docs/STATUS.md").write_text("Updated: %s\n" % time.strftime("%Y-%m-%d"))
    (p.P / "docs/reports").mkdir(exist_ok=True)
    (p.P / "docs/reports" / ("%s-CR-001.md" % time.strftime("%Y-%m-%d"))).write_text("# CR-001\n")
    p.git("add", "-A")
    p.git("commit", "-qm", "status + report")
    p.hk("Stop", last_assistant_message="Final.")
    return seen


set_level("off")
set_cfg(**{"hooks.dispatcher": "helpers"})
h = P("helpy")
check("6a precondition: flow level off, gate.engine unset, no flow state for the session", config.get("gate.engine") == "legacy" and not (STATE / ("flow.%s.json" % h.sid)).exists())
seen = drive(h)
want = ["scope", "scope", "approve", "do", "verify", "review", "deliver", "learn"]
got = [s for _l, s in seen]
check("6b helpers + flow off: stage after each step = " + " > ".join(want), got == want, got)
labels = dict(seen)
check("6c plan presented -> approve; owner's word -> do; build stop -> verify; QA PASS -> review; ACCEPT -> deliver; commit + Stop -> learn",
      labels["plan presented"] == "approve" and labels["owner approves"] == "do" and labels["build stop"] == "verify" and labels["QA PASS"] == "review"
      and labels["review ACCEPT"] == "deliver" and labels["committed + Stop"] == "learn", seen)
w = store.load(str(h.P))
cr1 = engine.get_cr(w, "CR-001")
check("6d STATUS dated + report at the learn stage: CR-001 delivered, none active", cr1 is not None and cr1["status"] == "delivered" and w["active"] is None, cr1)
check("6e the CR report was written for it (the tracker writes reports in shadow semantics too)", (h.P / "docs/reports" / ("%s-CR-001.md" % time.strftime("%Y-%m-%d"))).exists())
check("6f nothing refused in the whole run (every hook answer is empty or a plain note)", h.no_refusal(), [o[0][:150] for o in h.outs if refused(*o)])
check("6g flow never ran: no flow state file for the session", not (STATE / ("flow.%s.json" % h.sid)).exists())
# a refusal that playbook would have given is only logged: a Stop with the CR open and no review (cr_continue / cr_review_missing) in shadow
h2 = P("helpy2")
h2.hk("UserPromptSubmit", prompt="hello")
h2.open()
h2.sub("solution-architect", "Plan: x.")
h2.hk("PostToolUse", tool_name="ExitPlanMode", tool_input={"plan": "# Another\nstep"}, tool_response={})
h2.hk("UserPromptSubmit", prompt="approved, go")
(h2.P / "src/app.py").write_text("z = 1\nz2 = 2\n")
h2.sub("backend-engineer", "Built.")
o = h2.hk("Stop", last_assistant_message="Done for now.")
check("6h a Stop with a CR that is not verified/reviewed is not refused in helpers mode", h2.stage() == "verify" and h2.no_refusal() and not o, (h2.stage(), o))
# engine unset under v1 and under legacy: the tracker does nothing (behaviour unchanged)
for mode_name in ("v1", "legacy"):
    set_cfg(**{"hooks.dispatcher": mode_name})
    g = P("ctl-" + mode_name)
    g.hk("UserPromptSubmit", prompt="hello")
    g.sub("solution-architect", "Plan: x.")
    g.hk("PostToolUse", tool_name="ExitPlanMode", tool_input={"plan": "# Another\nstep"}, tool_response={})
    check("6i control: dispatcher %s with gate.engine unset: the tracker makes no change request" % mode_name, g.cr() is None, g.cr())
# v1 + gate.engine shadow + flow off: the tracker does NOT track (it still needs flow's team_seen; only helpers mode tracks without it, so a later switch to playbook inherits no evidence-free QA pass)
set_cfg(**{"hooks.dispatcher": "v1", "gate.engine": "shadow"})
set_level("off")
s1 = P("shadow-off")
s1.hk("UserPromptSubmit", prompt="hello")
s1.open()
s1.sub("solution-architect", "Plan: x.")
s1.hk("PostToolUse", tool_name="ExitPlanMode", tool_input={"plan": "# Another\nstep"}, tool_response={})
check("6j v1 + gate.engine shadow + flow off: the change request stays at scope (flowless tracking is helpers-only: nothing advances it, no QA is recorded) and nothing is refused", s1.stage() == "scope" and s1.no_refusal(), (s1.stage(), [o[0][:100] for o in s1.outs if refused(*o)]))
set_cfg(**{"hooks.dispatcher": "helpers", "gate.engine": "shadow"})
set_level("strict")
s2 = P("shadow-strict")
s2.hk("UserPromptSubmit", prompt="hello")
s2.open()
s2.sub("solution-architect", "Plan: x.")
s2.hk("PostToolUse", tool_name="ExitPlanMode", tool_input={"plan": "# Another\nstep"}, tool_response={})
check("6k helpers with the flow level strict: tracking works the same, flow still does not run (no flow state file) and nothing is refused", s2.stage() == "approve" and s2.no_refusal() and not (STATE / ("flow.%s.json" % s2.sid)).exists(), (s2.stage(),))
# gate.engine playbook set by hand next to helpers: the tracker still only shadows
set_cfg(**{"hooks.dispatcher": "helpers", "gate.engine": "playbook"})
s3 = P("play-helpers")
s3.hk("UserPromptSubmit", prompt="hello")
s3.open()
s3.sub("solution-architect", "Plan: x.")
s3.hk("PostToolUse", tool_name="ExitPlanMode", tool_input={"plan": "# Another\nstep"}, tool_response={})
for _ in range(3):
    s3.hk("Stop", last_assistant_message="Waiting.")
s3.hk("PreToolUse", tool_name="Agent", tool_input={"subagent_type": "backend-engineer", "prompt": "x"})
check("6l gate.engine playbook written by hand next to helpers: the tracker still does not refuse (plan not approved, Stop x3, agent call)", s3.no_refusal() and s3.stage() == "approve", (s3.stage(), [o[0][:120] for o in s3.outs if refused(*o)]))

# ====================================================================== 7. shipm sync --hooks helpers (sandbox settings.json)
sp = HOME / ".claude" / "settings.json"
sp.parent.mkdir(parents=True, exist_ok=True)
sp.write_text(json.dumps({"model": "opusplan", "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "/usr/local/bin/foreign-hook"}]}]}}, indent=2) + "\n")
set_cfg()
before = sp.read_bytes()
code, out, err = shipm("sync", "--hooks", "helpers", "--dry-run")
check("7a the dry run shows the diff with the dispatcher entries and writes nothing", code == 0 and "shipm-hook" in out and "UserPromptSubmit" in out and "nothing written" in out and sp.read_bytes() == before, (code, out[-300:], err[:200]))
check("7b the diff holds no flow gate and no slow Stop entry", "flow-gate" not in out and "--slow" not in out, out[:300])
code, out, err = shipm("sync", "--hooks", "helpers")
d = json.loads(sp.read_text()) if sp.exists() else {}
cmds = [h_["command"] for gs in d.get("hooks", {}).values() for g in gs for h_ in g["hooks"]]
check("7c written: helpers entries are there, the foreign hook and the model stay", code == 0 and any("shipm-hook UserPromptSubmit" in c for c in cmds) and "/usr/local/bin/foreign-hook" in cmds and d.get("model") == "opusplan", (code, out[-300:], err[:300]))
check("7d written: 10 dispatcher events, no --slow, no flow-gate, status line is the dispatcher", sum("shipm-hook" in c for c in cmds) == 10 and not any("--slow" in c or "flow-gate" in c for c in cmds) and "shipm-hook StatusLine" in json.dumps(d.get("statusLine")), cmds)
code, out, err = shipm("sync", "--hooks", "helpers", "--dry-run")
check("7e a second run changes nothing", code == 0 and "no change" in out, (code, out[-200:]))
code, out, err = shipm("sync", "--hooks", "v1", "--dry-run")
check("7f going from helpers to v1 is a visible diff (the v1 entries are the bigger set)", code == 0 and "would change" in out and "--slow" in out, (code, out[-200:]))

# ====================================================================== 8. the owner step and the config rules
SCRIPT = str(ROOT / "docs" / "owner-steps" / "helpers-on.sh")
HAVE_STEP = os.path.exists(SCRIPT)         # docs/owner-steps/** is lab-only: the public tree has no owner scripts, so the checks about the script are skipped there
_check_all = check
def step_check(*a, **k):
    if HAVE_STEP:
        return _check_all(*a, **k)


def owner_step(*a, stdin=""):
    e = {k: v for k, v in ENV.items() if k != "CLAUDECODE"}
    r = subprocess.run(["bash", SCRIPT] + list(a), env=e, capture_output=True, text=True, timeout=180, input=stdin)
    return r.returncode, r.stdout + r.stderr


sp.write_text(json.dumps({"model": "opusplan"}) + "\n")
set_cfg()
b0 = sp.read_bytes()
rc, o = owner_step()
step_check("8a dry run: prints the diff and the plan, exit 0, changes nothing (settings.json and config as they were)", rc == 0 and "DRY RUN done" in o and "shipm sync --hooks helpers" in o and sp.read_bytes() == b0 and config.get("hooks.dispatcher") == "legacy" and config.get("gate.engine") == "legacy", (rc, o[-400:]))
rc, o = owner_step("--run", stdin="yes\n")
step_check("8b --run with a wrong word: refused, nothing changed", rc == 2 and "not confirmed" in o and sp.read_bytes() == b0 and config.get("hooks.dispatcher") == "legacy", (rc, o[-300:]))
rc, o = owner_step("--run", stdin="")
step_check("8c --run with no input: refused, nothing changed", rc == 2 and sp.read_bytes() == b0 and config.get("hooks.dispatcher") == "legacy", (rc, o[-300:]))
rc, o = owner_step("--bogus")
step_check("8d an unknown flag is a usage error", rc == 2 and "usage" in o)
rc, o = owner_step("--run", stdin="helpers\n")
config._cache.clear()
d = json.loads(sp.read_text())
step_check("8e --run with the word: dispatcher helpers, gate.engine shadow, helpers registered, the check passes, the undo line is printed",
      rc == 0 and "DONE" in o and "FAIL" not in o and config.get("hooks.dispatcher") == "helpers" and config.get("gate.engine") == "shadow" and "shipm-hook UserPromptSubmit" in json.dumps(d) and d.get("model") == "opusplan" and "UNDO:" in o, (rc, o[-700:]))
rc, o = owner_step("--run", stdin="helpers\n")
step_check("8f running it again changes nothing and still passes", rc == 0 and "DONE" in o and "FAIL" not in o, (rc, o[-300:]))
if not HAVE_STEP:
    shipm("switch", "hooks.dispatcher", "helpers"); shipm("switch", "gate.engine", "shadow")
rc, o, e = shipm("switch", "gate.engine", "playbook")
check("8g gate.engine playbook next to hooks.dispatcher=helpers is refused (helpers never refuses)", rc != 0 and "helpers" in e, (rc, o, e[:300]))
rc, o, e = shipm("sync", "--hooks", "off")
rc2, o2, e2 = shipm("switch", "gate.engine", "legacy")
rc3, o3, e3 = shipm("switch", "hooks.dispatcher", "v1")
rc4, o4, e4 = shipm("switch", "gate.engine", "playbook")
rc5, o5, e5 = shipm("switch", "hooks.dispatcher", "helpers")
check("8h undo path: sync off, gate.engine legacy, dispatcher v1 work; v1 + playbook is still allowed (unchanged); helpers while playbook is set is refused", rc == 0 and rc2 == 0 and rc3 == 0 and rc4 == 0 and rc5 != 0 and "playbook" in e5, (rc, rc2, rc3, rc4, rc5, e5[:200]))

# ====================================================================== 9. helpers mode never falls back to the old blocking scripts
#   9a core cannot be imported (a copy of the shim + the legacy scripts in a folder without the package): without --helpers the legacy plan-approval script refuses (control),
#      with --helpers the same call is exit 0 and no output;  9b a broken config file and --helpers: helpers behaviour, no deny;  9c the registered helpers command carries --helpers
import shutil, tempfile
SB = pathlib.Path(tempfile.mkdtemp(prefix="shipmiracle-nocore-"))
(SB / "hooks").mkdir()
for f in (ROOT / "hooks").iterdir():
    if f.suffix == ".sh" or f.name == "shipm-hook":
        shutil.copy(f, SB / "hooks" / f.name)
NOCORE = str(SB / "hooks" / "shipm-hook")


LH = SB / "home"; (LH / ".local" / "state" / "shipmiracle").mkdir(parents=True)      # the legacy scripts keep their state under $HOME/.local/state/shipmiracle
(LH / ".local" / "state" / "shipmiracle" / "plan-pending.s1").write_text(str(int(time.time())))


def shim_at(path, argv, event, **kw):
    d = {"hook_event_name": event, "session_id": "s1", "cwd": PD}
    d.update(kw)
    r = subprocess.run([sys.executable, path] + argv, input=json.dumps(d).encode(), capture_output=True, env=dict(env2, HOME=str(LH)), timeout=60)
    return r.stdout, r.stderr, r.returncode


EDIT = dict(tool_name="Edit", tool_input={"file_path": PD + "/a.py", "old_string": "a", "new_string": "b"})
set_cfg(**{"hooks.dispatcher": "helpers"})
(STATE / "plan-pending.s1").write_text(str(int(time.time())))
o, e, c = shim_at(NOCORE, ["PreToolUse"], "PreToolUse", **EDIT)
check("9a control: core import broken, no --helpers: the legacy script refuses the Edit after a plan", refused(o, e, c), (o[:200], e[:150], c))
o, e, c = shim_at(NOCORE, ["PreToolUse", "--helpers"], "PreToolUse", **EDIT)
check("9a core import broken + --helpers: exit 0, no output, no deny", c == 0 and not o.strip() and not e.strip(), (o[:200], e[:150], c))
o, e, c = shim_at(NOCORE, ["Stop", "--helpers"], "Stop", last_assistant_message="Next I will run the build.", transcript_path=str(TP))
check("9a core import broken + --helpers on Stop: exit 0, no block", c == 0 and not o.strip() and not e.strip(), (o[:200], e[:150], c))
(CONF / "config.json").write_text("{")
core._FILES.clear(); config._cache.clear()
o, e, c = shim_at(SHIM, ["PreToolUse", "--helpers"], "PreToolUse", **EDIT)
check("9b config file `{` + --helpers (real shim): helpers behaviour, exit 0, no deny", c == 0 and not refused(o, e, c), (o[:200], e[:150], c))
o, e, c = shim_at(SHIM, ["Stop", "--helpers"], "Stop", last_assistant_message="Next I will run the build.", transcript_path=str(TP))
check("9b config file `{` + --helpers on Stop: no block", c == 0 and not refused(o, e, c), (o[:200], e[:150], c))
(CONF / "config.json").write_text(json.dumps({"hooks.dispatcher": "v1"}))
core._FILES.clear(); config._cache.clear()
o, e, c = shim_at(SHIM, ["PreToolUse", "--helpers"], "PreToolUse", **EDIT)
check("9b config says v1 but the registration says --helpers: still helpers (no deny)", c == 0 and not refused(o, e, c), (o[:200], e[:150], c))
check("9c every registered helpers command (events and status line) carries --helpers; v1 does not", all(r[2].endswith(" --helpers") for r in spec.entries(spec.build("helpers"))) and spec.build("helpers")["statusLine"]["command"].endswith(" StatusLine --helpers")
      and not any("--helpers" in r[2] for r in spec.entries(spec.build("v1"))), spec.entries(spec.build("helpers"))[:2])
core._FORCE_HELPERS[0] = False
set_cfg()
prep("")
shutil.rmtree(SB, ignore_errors=True)

print("hooks_helpers_test: %d checks, %d failed" % (n_checks, fails))
sys.exit(1 if fails else 0)
