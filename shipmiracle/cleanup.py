"""`shipm cleanup`: deletes ONLY things that can be rebuilt or re-fetched, and only after many independent checks. A DELETING tool: safety is the job.

Modes: `shipm cleanup` = read-only preview (writes nothing, anywhere); `--run` deletes (refused unless config cleanup.enabled is on); `--scheduled` is the timer's call
(off -> one line; Mac busy -> "skipped: busy"; deletes only when cleanup.delete is on, else it writes the preview report); `--last [--short]` shows the last report.
It registers no hook and does not care whether the guards are on or off.

Scope. Only registry entries with role `project` (helper, workspace and public-engine roles, and git worktrees, are never projects). Every root is a realpath.
Writes only under <state>/v1/cleanup/: last.md (the report), runs.json (last 8 runs, sizes and counts only), audit.log (JSON lines, 0600, rotated at 1 MB, one line
per deletion: time, class, project, relative path, size, reason).

Class 1, build folders and caches. Top-level names only: build dist .next .turbo coverage test-results playwright-report __pycache__ .pytest_cache .gradle .build
DerivedData. Needs ALL of: tidy's "regenerable" rules (git-ignored, nothing tracked inside, stack marker present); newest file inside >= 7 days old; no secret-looking
file inside (tidy.SECRET_GLOBS); the top-level name is not a symlink; same device as the project root; realpath inside the root; not in use (open file or process cwd,
from ONE `lsof -nP -F pn` snapshot at the start; any lsof failure makes every in-use check fail closed = skip); the whole folder was measured within budget.
node_modules, .venv and Pods are never deleted BY CLASS 1, only counted ("rebuild needs network"); but removing a whole clean merged worktree (class 4) removes the ignored
regenerable folders inside it too (node_modules, .venv, Pods, build ...). Global DerivedData (~/Library/Developer/Xcode/DerivedData/*): only when
info.plist WorkspacePath is inside a registered project root, >= 7 days old, not in use; anything else is listed under "needs your decision".
Deleting is fd based: every folder is opened O_NOFOLLOW from a directory fd and entries are unlinked with dir_fd, so a link is never followed and another volume is never
entered; the item's (device, inode) is compared with the scan right before the first unlink.
Class 2, simulators: only the Xcode test-clone device set (xcrun simctl --set ~/Library/Developer/XCTestDevices); a device must be Shutdown and its folder idle >= 1 day, and no
xcodebuild/simctl process may run (else the class is skipped). The default device set is never touched; unavailable devices are listed for your decision.
Class 3, Docker: only when `docker info` answers within 10 s and the context endpoint is unix://. Allowed commands (exact argv, checked in code): `image prune -f` (dangling
only) and `builder prune -f --filter until=168h` (only when `docker buildx inspect` shows the local docker-driver builder). NO volume prune, ever: unused volumes are only counted
and listed under "needs your decision" (an unused anonymous volume can be a removed database container's data). Never -a / --all, never a volume or a stopped container.
Class 4, worktrees: not the main one, not locked, not detached; tip is an ancestor of refs/remotes/origin/<default> (merged and pushed as of the last fetch; a stale ref only
causes a skip); `git status --porcelain --untracked-files=all --ignored` (config and global excludes overridden) shows nothing but ignored top-level entries; `git ls-files -v`
shows no assume-unchanged / skip-worktree flag (else "needs your decision"); every ignored entry is a regenerable folder (tidy's stack-marker rule), has no secret-looking file and
is >= 7 days old, else the worktree is kept for your decision; no commit in the last 3 days; not in use. Right before the removal all of this and a FRESH lsof are asked again;
any change aborts that item. Removed with `git worktree remove <path>` (never --force) then `git worktree prune`; that deletes the whole folder, so the ignored regenerable
folders inside it (node_modules, .venv, Pods, build ...) go with it. Branches stay. A worktree with a .gitmodules is left for your decision before git status is run in it.
A `!` line in .gitignore that could re-include anything at or below a candidate sends it to "needs your decision".
Ages use max(mtime, ctime) of the newest file (a folder copied with an old mtime keeps its fresh ctime). Class 1 names are matched against the real on-disk names (a tracked
Build/ is never mistaken for build/) and against tracked paths case-folded. Git is asked through the hardened runner only (user/global config and global excludes off):
the ignoring rule must come from a TRACKED .gitignore (.git/info/exclude -> "needs your decision"); a `.git` anywhere inside a candidate (nested repo, linked worktree), or a
registered worktree of the project below it, also means "needs your decision". Registered roots that are `/`, shallower than 3 components, the home or contain the home are refused.
Under SHIPMIRACLE_TEST=1 only a stand-in docker (temp folder or tests/fakes) is ever started. A "deleting" audit line is written BEFORE each deletion; if it cannot be written nothing is deleted.
Limits: 900 s wall clock; git 20 s, lsof 60 s, docker 60 s, simctl 30 s per command; nice 10; one thread; at most 200 items and 50 GiB per run (the rest is reported as
"cap reached"). The kill file <config>/cleanup.stop is checked before every item (and every 256 entries inside a folder). The last refusal before any delete rejects hard-never
paths (the home folder, ~/.claude, iCloud, OneDrive, Photos, .git, keys) and anything that is not below a project root or a known cache.
External tools (git, lsof, docker, xcrun, ps) go through `run_tool`: argv list, no shell, clean environment, cwd=/, PATH without relative entries, binary resolved once to an
absolute path, timeout, exact argv allow-list.
The report shows names through tidy.clean(), never an absolute home path, no file contents and no environment values."""
from __future__ import annotations

import bisect
import contextlib
import json
import os
import plistlib
import re
import signal
import stat
import subprocess
import time
import unicodedata
from pathlib import Path

from . import LockTimeout, NotFound, SafetyError, ShipmiracleError, UsageError
from . import config, paths, state, tidy
from .tidy import clean, human_bytes

# ---------------------------------------------------------------- limits
TOTAL_SECONDS = 900.0
GIT_T, LSOF_T, DOCKER_T, SIMCTL_T, DOCKER_INFO_T, PS_T, HOST_T = 20.0, 60.0, 60.0, 30.0, 10.0, 10.0, 30.0
MAX_ITEMS = 200
MAX_BYTES = 50 * 1024 ** 3
MIN_AGE_DAYS = 7
SIM_IDLE_DAYS = 1
WT_RECENT_DAYS = 3
RUNS_KEEP = 8
AUDIT_MAX = 1024 * 1024
MEASURE_ENTRIES = 1_000_000
MEASURE_SECONDS = 20.0
MAX_DEPTH = 128
PLIST_MAX = 1024 * 1024
OUT_CAP = 256 * 1024 * 1024
STOP_NAME = "cleanup.stop"

CLASS1_NAMES = ("build", "dist", ".next", ".turbo", "coverage", "test-results", "playwright-report", "__pycache__", ".pytest_cache", ".gradle", ".build", "DerivedData")
NETWORK_NAMES = ("node_modules", ".venv", "Pods")                        # never deleted, only counted
WT_REGEN = frozenset(CLASS1_NAMES + NETWORK_NAMES)                       # ignored top-level names a removed worktree may hold
CLASS_ORDER = ("build", "derived", "simulator", "worktree", "docker")
CLASS_TITLE = {"build": "build folder", "derived": "Xcode DerivedData", "simulator": "test simulator", "worktree": "git worktree", "docker": "Docker"}
UDID_RE = re.compile(r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}")
SHA_RE = re.compile(r"[0-9a-f]{40}([0-9a-f]{24})?")
BRANCH_RE = re.compile(r"[A-Za-z0-9._][A-Za-z0-9._/-]{0,200}")
RECLAIM_RE = re.compile(r"reclaimed space:\s*([0-9]+(?:\.[0-9]+)?)\s*([kKMGT]?B)", re.I)
_UNITS = {"B": 1, "KB": 1000, "MB": 1000 ** 2, "GB": 1000 ** 3, "TB": 1000 ** 4}
_ENV_KEYS = ("PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "USER", "LOGNAME")
_DOCKER_ENV = ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG")


class Aborted(ShipmiracleError):
    """The kill file appeared, or the 900 s ran out, in the middle of an item."""
    exit_code = 0


# ---------------------------------------------------------------- the one place external tools are started
class Res(object):
    def __init__(self, rc=None, out="", err="", timed_out=False, missing=False):
        self.rc, self.out, self.err, self.timed_out, self.missing = rc, out, err, timed_out, missing

    @property
    def ok(self) -> bool:
        return self.rc == 0 and not self.timed_out and not self.missing


def _is_docker_allowed(argv) -> bool:
    return tuple(argv) in (
        ("docker", "info", "--format", "{{.ServerVersion}}"),
        ("docker", "buildx", "inspect"),
        ("docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"),
        ("docker", "container", "ls", "--filter", "status=exited", "-q"),
        ("docker", "image", "ls", "--filter", "dangling=true", "-q"),
        ("docker", "volume", "ls", "-q"),
        ("docker", "volume", "ls", "-q", "--filter", "dangling=true"),
        ("docker", "image", "prune", "-f"),
        ("docker", "builder", "prune", "-f", "--filter", "until=168h"))


def _check_argv(argv) -> None:
    """The exact allow-list of everything this module may start. SafetyError for anything else (a bug, never input)."""
    if not argv or not all(isinstance(x, str) and "\0" not in x for x in argv):
        raise SafetyError("cleanup: bad command line")
    tool = argv[0]
    if tool == "docker":
        if any(x in ("-a", "--all") or x.startswith("--all=") or (x.startswith("-") and not x.startswith("--") and "a" in x[1:]) for x in argv):
            raise SafetyError("cleanup: a docker command with -a/--all is never allowed")
        if not _is_docker_allowed(argv):
            raise SafetyError("cleanup: this docker command is not on the allow-list")
    elif tool == "xcrun":
        sd = str(xctest_set())
        ok = len(argv) >= 6 and argv[1:4] == ["simctl", "--set", sd] and (argv[4:] == ["list", "-j"] or (argv[4] == "delete" and len(argv) == 6 and UDID_RE.fullmatch(argv[5])))
        if not ok:
            raise SafetyError("cleanup: this xcrun command is not on the allow-list")
    elif tool == "lsof":
        if argv != ["lsof", "-nP", "-F", "pn"]:
            raise SafetyError("cleanup: this lsof command is not on the allow-list")
    elif tool == "ps":
        if argv != ["ps", "-axo", "comm="]:
            raise SafetyError("cleanup: this ps command is not on the allow-list")
    elif tool == "git":
        i = argv.index("-C") + 2 if "-C" in argv else -1
        sub = argv[i:] if i > 0 else []
        if sub[:1] == ["worktree"]:
            ok = sub[1:] == ["list", "--porcelain", "-z"] or sub == ["worktree", "prune"] or (len(sub) == 3 and sub[1] == "remove" and not sub[2].startswith("-"))
        elif sub[:1] == ["status"]:
            ok = sub[1:] == ["--porcelain", "--untracked-files=all", "--ignored"]
        elif sub[:1] == ["config"]:
            ok = sub == ["config", "--name-only", "--get-regexp", "^filter\\."]
        elif sub[:1] == ["hash-object"]:
            ok = sub == ["hash-object", "--no-filters", "--", ".gitignore"]
        elif sub[:1] == ["ls-files"]:
            ok = sub[1:] in (["-v"], ["-z"])
        elif sub[:1] == ["check-ignore"]:
            ok = sub[1:3] == ["-v", "--"] and 4 <= len(sub) <= 3 + len(CLASS1_NAMES) and all(x in CLASS1_NAMES for x in sub[3:])
        elif sub[:1] == ["merge-base"]:
            ok = len(sub) == 4 and sub[1] == "--is-ancestor" and not sub[2].startswith("-") and sub[3].startswith("refs/remotes/origin/")
        elif sub[:1] == ["symbolic-ref"]:
            ok = sub[1:] == ["-q", "refs/remotes/origin/HEAD"]
        elif sub[:1] == ["rev-parse"]:
            ok = sub in (["rev-parse", "HEAD"], ["rev-parse", "HEAD:.gitignore"]) or (len(sub) == 4 and sub[1:3] == ["--verify", "-q"] and sub[3].startswith("refs/remotes/origin/"))
        elif sub[:1] == ["log"]:
            ok = len(sub) == 4 and sub[1] == "-1" and sub[2] == "--format=%ct %at" and SHA_RE.fullmatch(sub[3]) is not None
        else:
            ok = False
        if not ok or any(x in ("--force", "-f", "-D", "--delete") for x in sub):
            raise SafetyError("cleanup: this git command is not on the allow-list")
    else:
        raise SafetyError("cleanup: %s is not an allowed tool" % tool)


_WHICH = {}


def _clean_path() -> str:
    """PATH without empty or relative entries (a relative entry would make the tool depend on the folder we run in)."""
    parts = [x for x in os.environ.get("PATH", "").split(":") if x.startswith("/")]
    return ":".join(parts) or "/usr/bin:/bin"


def _which(name, path):
    """Absolute path of tool `name` in `path`, or None. Resolved once per (name, PATH)."""
    key = (name, path)
    if key not in _WHICH:
        _WHICH[key] = next((os.path.join(d, name) for d in path.split(":") if os.path.isfile(os.path.join(d, name)) and os.access(os.path.join(d, name), os.X_OK)), None)
    return _WHICH[key]


def _is_test_shim(exe) -> bool:
    """Under a test run a tool must be a stand-in: a file under a temp folder or this checkout's tests/fakes (never the real docker daemon's client)."""
    real = os.path.realpath(exe)
    return paths._under_temp(real) or _inside(real, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tests", "fakes"))


def run_tool(argv, timeout, inherit_env=False, env_extra=None, _skip_check=False) -> Res:
    """Start one external command: argv list, no shell, clean environment and PATH (absolute entries only), cwd=/, own session (killed as a group on timeout), binary
    resolved through PATH once and started by its absolute path."""
    if not _skip_check:
        _check_argv(argv)
    if timeout <= 0:
        return Res(timed_out=True)
    path = _clean_path()
    if inherit_env:
        env = dict(os.environ)
    else:
        env = {k: os.environ[k] for k in _ENV_KEYS if k in os.environ}
        if argv[0] == "docker":
            env.update({k: os.environ[k] for k in _DOCKER_ENV if k in os.environ})
        if os.environ.get("SHIPMIRACLE_TEST") == "1":          # test shims read their own switches (SHIPMIRACLE_FAKE_*); nothing else passes
            env.update({k: v for k, v in os.environ.items() if k.startswith("SHIPMIRACLE_FAKE_")})
        if argv[0] == "git":
            env.update({"GIT_OPTIONAL_LOCKS": "0", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
                        "XDG_CONFIG_HOME": "/nonexistent", "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1"})
    env["PATH"] = path
    env.update(env_extra or {})
    exe = argv[0] if argv[0].startswith("/") else _which(argv[0], path)
    if exe is None:
        return Res(missing=True)
    if argv[0] == "docker" and os.environ.get("SHIPMIRACLE_TEST") == "1" and not _is_test_shim(exe):
        raise SafetyError("cleanup: a test run never talks to the real Docker")
    try:
        p = subprocess.Popen([exe] + list(argv[1:]), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False, env=env, cwd="/", start_new_session=True)
    except (OSError, subprocess.SubprocessError):
        return Res(missing=True)
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            p.kill()
        try:
            p.communicate(timeout=5)
        except Exception:
            pass
        return Res(timed_out=True)
    if len(out) > OUT_CAP:
        return Res(rc=None, err="output too large")
    return Res(p.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")[:2000])


# ---------------------------------------------------------------- paths and gates
def xctest_set():
    return paths.home() / "Library" / "Developer" / "XCTestDevices"


def derived_dir():
    return paths.home() / "Library" / "Developer" / "Xcode" / "DerivedData"


def stop_file():
    return paths.config_dir() / STOP_NAME


def _flag(key) -> bool:
    """A config switch; an unreadable config counts as off (fail closed)."""
    try:
        return bool(config.get(key))
    except ShipmiracleError:
        return False


def cleanup_dir():
    return state.root() / "cleanup"


def _homes():
    out = []
    for h in (paths.home(), paths.real_home()):
        r = os.path.realpath(str(h))
        if r not in out:
            out.append(r)
    return out


def _inside(p, root) -> bool:
    p, root = paths.fold(p), paths.fold(root).rstrip("/")
    return p == root or p.startswith(root + "/")


def disp(path) -> str:
    """A path for a report: ~/... under the home, else cleaned absolute; never the real home path."""
    p = os.path.realpath(str(path)) if str(path).startswith("/") else str(path)
    for h in _homes() + [str(paths.home())]:
        h = h.rstrip("/")
        if p == h:
            return "~"
        if p.startswith(h + "/"):
            return clean("~" + p[len(h):], 200)
    return clean(p, 200)


_NEVER_UNDER = (".claude", ".ssh", ".gnupg", "Library/Mobile Documents", "Library/CloudStorage", "Library/Keychains", "Library/Photos", "Pictures", ".aws", ".config")


def refusal(real, allowed_roots=None, strict_inside=True):
    """Why `real` (a realpath) must never be deleted, or None. Hard-never paths, then the 'below a project root or a known cache' rule (when allowed_roots is given)."""
    if real == "/" or not real.startswith("/"):
        return "not an absolute path"
    for h in _homes():
        if paths.fold(real) == paths.fold(h):
            return "the home folder"
        for sub in _NEVER_UNDER:
            if _inside(real, os.path.join(h, sub)):
                return "a protected folder (%s)" % sub
    for part in paths.fold(real).split("/"):
        if part == ".git" or part == "mobile documents" or part.startswith("onedrive") or part == "photos" or part.endswith(".photoslibrary") or part == "com~apple~clouddocs":
            return "a protected folder (%s)" % clean(part, 40)
    if os.environ.get("SHIPMIRACLE_TEST") == "1" and not paths._under_temp(real):
        return "a test run never deletes outside the temp folders"
    if allowed_roots is not None:
        if not any(_inside(real, r) and (not strict_inside or paths.fold(real) != paths.fold(r)) for r in allowed_roots):
            return "not below a project root or a known cache"
    return None


# ---------------------------------------------------------------- run context
def _scan_now() -> float:
    """The clock for ages. Tests only (SHIPMIRACLE_TEST=1): SHIPMIRACLE_CLEANUP_SCAN_NOW = epoch seconds, so a fixture made 'now' can be judged 30 days later (a folder's
    ctime cannot be back-dated, and ages use max(mtime, ctime))."""
    seam = os.environ.get("SHIPMIRACLE_CLEANUP_SCAN_NOW") if os.environ.get("SHIPMIRACLE_TEST") == "1" else None
    try:
        return float(seam) if seam else time.time()
    except ValueError:
        return time.time()


class Context(object):
    """Clock, counters, kill-file check and the lsof snapshot of one run. `now` and `host_busy` are seams for tests."""
    def __init__(self, now=None, host_busy=None, seconds=TOTAL_SECONDS):
        self.t0 = time.monotonic()
        self.seconds = seconds
        self.now = _scan_now() if now is None else now
        self.host_busy = host_busy
        self.skipped = {}
        self.inuse = None

    def left(self) -> float:
        return self.seconds - (time.monotonic() - self.t0)

    def expired(self) -> bool:
        return self.left() <= 0

    def stop_requested(self) -> bool:
        return os.path.lexists(str(stop_file()))

    def check(self) -> None:
        if self.stop_requested():
            raise Aborted("stopped: the kill file %s exists" % STOP_NAME)
        if self.expired():
            raise Aborted("stopped: the %d s limit is used up" % self.seconds)

    def skip(self, cls, reason, n=1) -> None:
        k = "%s: %s" % (CLASS_TITLE.get(cls, cls), reason)
        self.skipped[k] = self.skipped.get(k, 0) + n

    def tool(self, argv, limit, **kw) -> Res:
        return run_tool(argv, min(limit, self.left()), **kw)

    def git(self, root, args, limit=GIT_T, filters=()) -> Res:
        """One git call through the hardened runner. Global -c settings live HERE (never in the allow-listed part); `filters` = driver names whose clean/smudge/process
        commands are blanked for this call (see filter_names): a configured filter driver would otherwise run a command during `git status` / `git worktree remove`."""
        fl = []
        for n in filters:
            for k, v in (("clean", ""), ("smudge", ""), ("process", ""), ("required", "false")):
                fl += ["-c", "filter.%s.%s=%s" % (n, k, v)]
        argv = ["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-c", "core.quotepath=false", "-c", "status.showUntrackedFiles=all",
                "-c", "core.excludesFile=/dev/null", "-c", "protocol.allow=never", "-c", "core.pager=cat"] + fl + ["-C", root] + list(args)
        return self.tool(argv, limit, env_extra={"GIT_CEILING_DIRECTORIES": os.path.dirname(os.path.abspath(root))})

    def filter_names(self, *roots):
        """Sorted names of every `filter.<name>.*` driver in the repository's config (and its included files; global/system config is switched off), or None when git cannot
        say or a name is unusual. `git config --get-regexp` runs nothing. Cached per folder."""
        cache = self.__dict__.setdefault("_filters", {})
        names = set()
        for root in roots:
            if root not in cache:
                r = self.git(root, ["config", "--name-only", "--get-regexp", "^filter\\."])
                if r.timed_out or r.missing or r.rc not in (0, 1):
                    cache[root] = None
                else:
                    found, bad = set(), False
                    for ln in r.out.split("\n"):
                        if not ln.strip():
                            continue
                        m = re.fullmatch(r"filter\.([A-Za-z0-9_][A-Za-z0-9_.-]*)\.[A-Za-z]+", ln.strip())
                        if m:
                            found.add(m.group(1))
                        else:
                            bad = True
                    cache[root] = None if bad else found
            if cache[root] is None:
                return None
            names |= cache[root]
        return sorted(names)


class InUse(object):
    """Open files and process working folders, from one `lsof -nP -F pn`. ok=False (lsof failed or timed out) makes every check say 'in use'."""
    def __init__(self, ok, names=()):
        self.ok = ok
        keys = sorted(set(paths.fold(n) for n in names))
        self.set, self.sorted = set(keys), keys

    def hit(self, real) -> bool:
        if not self.ok:
            return True
        k = paths.fold(real).rstrip("/")
        if k in self.set:
            return True
        i = bisect.bisect_left(self.sorted, k + "/")
        return i < len(self.sorted) and self.sorted[i].startswith(k + "/")


def snapshot_inuse(ctx) -> InUse:
    r = ctx.tool(["lsof", "-nP", "-F", "pn"], LSOF_T)
    if r.timed_out or r.missing or r.rc not in (0, 1) or not r.out.strip():
        return InUse(False)
    names, cache = [], {}
    for ln in r.out.split("\n"):
        if not ln.startswith("n/"):
            continue
        n = ln[1:]
        names.append(n)                                  # as lsof printed it, and with the folder part resolved (/var -> /private/var): both count
        d, b = os.path.split(n)
        if d not in cache:
            cache[d] = os.path.realpath(d)
        names.append(os.path.join(cache[d], b))
    return InUse(True, names)


# ---------------------------------------------------------------- measuring
def _mc(st) -> float:
    """The newer of mtime and ctime: a file copied or unpacked with an old mtime (cp -p, unzip) still has a fresh ctime and must keep its folder."""
    return max(st.st_mtime, st.st_ctime)


def _looks_bare(kinds) -> bool:
    """A git directory (bare repo, or a --separate-git-dir): HEAD (file) + objects (dir) + refs (dir), names compared case-insensitively."""
    return (stat.S_ISREG(kinds.get("head", 0)) and stat.S_ISDIR(kinds.get("objects", 0)) and stat.S_ISDIR(kinds.get("refs", 0)))


def _gitdir_file(fd, name, st) -> bool:
    """True for a small regular file called *.git that starts with `gitdir:` (a link to a git directory elsewhere); True also when it cannot be read (fail closed)."""
    if not stat.S_ISREG(st.st_mode) or st.st_size > 4096:
        return False
    try:
        f = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=fd)
    except OSError:
        return True
    try:
        return os.read(f, 7) == b"gitdir:"
    except OSError:
        return True
    finally:
        os.close(f)


def measure_ct(entry_st, name, parent_fd, rel, root_dev, b, depth=0):
    """tidy.measure with one change: the newest time is max(mtime, ctime). (allocated bytes, newest time). A directory is walked (never through a link, never into
    another volume); anything else is lstat only. tidy.py itself is unchanged."""
    if not b.tick():
        b.incomplete = True
        return 0, _mc(entry_st)
    if tidy._secret(name):
        b.secret = True
    if depth > 0 and name.lower() == ".git":              # a nested repository or a linked worktree (file or folder, any depth): may hold work that exists nowhere else
        b.gitdir = True
        b.incomplete = True
    newest = _mc(entry_st)
    if stat.S_ISDIR(entry_st.st_mode):
        if entry_st.st_dev != root_dev:
            b.skip_volume(rel)
            return 0, newest
        if depth >= tidy.MAX_DEPTH or b.late():
            b.incomplete = True
            return 0, newest
        try:
            fd = tidy._open_dir(name, parent_fd)
        except OSError:
            b.skip_unreadable(rel)
            return 0, newest
        total = 0
        kinds = {}
        try:
            try:
                with os.scandir(fd) as it:
                    for e in it:
                        if b.partial:
                            break
                        try:
                            st = e.stat(follow_symlinks=False)
                        except OSError:
                            b.incomplete = True              # an entry that cannot be looked at: the folder is not fully known
                            continue
                        kinds[e.name.lower()] = st.st_mode
                        if e.name.lower().endswith(".git") and _gitdir_file(fd, e.name, st):
                            b.gitdir = True
                            b.incomplete = True
                        sz, nw = measure_ct(st, e.name, fd, rel + "/" + e.name, root_dev, b, depth + 1)
                        total += sz
                        newest = max(newest, nw)
            except OSError:
                b.skip_unreadable(rel)
                return 0, newest
            if _looks_bare(kinds):
                b.gitdir = True
                b.incomplete = True
        finally:
            os.close(fd)
        return total + getattr(entry_st, "st_blocks", 0) * 512, newest
    if entry_st.st_nlink > 1 and stat.S_ISREG(entry_st.st_mode):
        key = (entry_st.st_dev, entry_st.st_ino)
        if key in b.seen:
            return 0, newest
        b.seen.add(key)
    return getattr(entry_st, "st_blocks", 0) * 512, newest


def _measure(parent_fd, name, st, dev, ctx, entries=MEASURE_ENTRIES, seconds=MEASURE_SECONDS):
    """(allocated bytes, newest max(mtime, ctime), budget) of one item (never through a link, never into another volume)."""
    b = tidy.Budget(entries, max(1.0, min(seconds, ctx.left())))
    b.gitdir = False
    sz, newest = measure_ct(st, name, parent_fd, name, dev, b)
    return sz, newest, b


def _complete(b) -> bool:
    return not (b.partial or b.incomplete)


def _age_days(newest, now) -> int:
    return max(0, int((now - newest) // 86400))


def _item(cls, project, rel, size, newest, now, reason, act, size_known=True):
    return {"cls": cls, "project": clean(project, 80), "path": rel, "bytes": int(size), "bytes_known": size_known, "newest": int(newest) if newest else 0,
            "age_days": _age_days(newest, now) if newest else None, "reason": clean(reason, 200), "status": "candidate", "_act": act}


# ---------------------------------------------------------------- scan: projects
def _bad_root(real):
    """Why a registered folder can never be a cleaning root, or None: / itself, fewer than 3 path components, the home folder, or a folder that contains the home."""
    if len([x for x in real.split("/") if x]) < 3:
        return "is too shallow (fewer than 3 path components)"
    for h in _homes():
        if _inside(h, real):
            return "is or contains the home folder"
    return None


def registered_projects():
    """[(name, realpath root)] of registry entries with role `project` (read-only). ([], note) when the registry cannot be used."""
    from . import projects, registry
    mode = projects.listing_mode()
    if mode != "registry":
        return [], "the project registry is %s: no project is cleaned until `shipm doctor` is green" % ("missing" if mode == "fresh" else "unreadable")
    try:
        reg = registry.load()["projects"]
    except ShipmiracleError:
        return [], "the project registry cannot be read"
    out, seen, notes = [], set(), []
    for p in projects.list_projects():
        e = reg.get(p.id)
        if e is None or registry.role_of(e) != "project":
            continue
        real = os.path.realpath(p.real)
        why = _bad_root(real)
        if why:
            notes.append("project %s is not cleaned: its folder %s" % (clean(p.name, 60), why))
            continue
        k = paths.fold(real)
        if k in seen:
            continue
        seen.add(k)
        out.append((p.name, real))
    return out, ("; ".join(notes[:5]) if notes else None)


@contextlib.contextmanager
def _guard(ctx, cls):
    """One candidate must never crash the whole report: an OSError while looking at it (it vanished, a permission changed) skips THAT candidate (fail closed)."""
    try:
        yield
    except OSError:
        ctx.skip(cls, "vanished or unreadable while scanning")


def _tracked(ctx, root):
    """(set of case-folded NFC first and first-two components of every tracked path, set of tracked .gitignore paths, ok) from `git ls-files -z` through the hardened runner."""
    r = ctx.git(root, ["ls-files", "-z"])
    if not r.ok:
        return set(), set(), False
    pre, gi = set(), set()
    for p in r.out.split("\0"):
        if not p:
            continue
        full = tidy.nfc(p)
        parts = full.split("/")
        pre.add(paths.fold(parts[0]))
        if len(parts) > 1:
            pre.add(paths.fold(parts[0] + "/" + parts[1]))
        if parts[-1] == ".gitignore":
            gi.add(full)
    return pre, gi, True


_CHECK_IGNORE_RE = re.compile(r"(.*?):(\d+):([^\t]*)\t(.+)")


def _ignore_sources(ctx, root, names):
    """{name: source file} for the names a rule really ignores, from `git check-ignore -v` (user/global config and global excludes switched off by the runner), or None
    when git cannot answer. A negated rule (!pattern) does not ignore. The source is the file the winning rule is in, relative to the repository (.gitignore, .git/info/exclude ...).
    The names are the fixed class 1 names (plain ASCII), so the line-based output is unambiguous."""
    if not names:
        return {}
    r = ctx.git(root, ["check-ignore", "-v", "--"] + list(names))
    if r.timed_out or r.missing or r.rc not in (0, 1):
        return None
    out = {}
    for ln in r.out.split("\n"):
        m = _CHECK_IGNORE_RE.fullmatch(ln)
        if m and m.group(3) and not m.group(3).startswith("!"):
            out[tidy.nfc(m.group(4))] = m.group(1)
    return out


def _read_negations(dir_path):
    """Patterns of every `!` line of <dir>/.gitignore (a plain file only), without the `!`. None = the file exists but cannot be read as a plain small file (callers then
    treat every name as reached). [] = no file or no negation line. Read with O_NOFOLLOW; a symlinked .gitignore is None."""
    p = os.path.join(dir_path, ".gitignore")
    try:
        st = os.lstat(p)
    except FileNotFoundError:
        return []
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode) or st.st_size > PLIST_MAX:
        return None
    try:
        fd = os.open(p, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        data = os.read(fd, PLIST_MAX + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    out = []
    for ln in data.decode("utf-8", "replace").split("\n"):
        ln = ln.rstrip("\r")
        if ln.startswith("!"):
            out.append(ln[1:].strip())
    return out


def _negation_reaches(negs, name) -> bool:
    """True when a `!` pattern could re-include something at or below the top-level folder `name`. Conservative: only an ANCHORED pattern (a leading / or a / before its end)
    whose first component is a literal (no * ? [ \\) different from `name` counts as unrelated; anything else (`!notes.md`, `!**/x`, `!*.md`, `!build/x`) reaches."""
    if negs is None:
        return True
    for p in negs:
        core = p.rstrip("/")
        anchored = p.startswith("/") or "/" in core
        first = p.lstrip("/").split("/", 1)[0]
        if not anchored or not first or any(c in first for c in "*?[\\") or paths.fold(first) == paths.fold(name):
            return True
    return False


def _gitignore_committed(ctx, root):
    """True only when the root .gitignore is a plain file (not a link) whose bytes are exactly the committed ones: `git rev-parse HEAD:.gitignore` equals
    `git hash-object --no-filters -- .gitignore`. An uncommitted or staged-only rule is not trusted to say a folder is rebuildable."""
    try:
        st = os.lstat(os.path.join(root, ".gitignore"))
    except OSError:
        return False
    if not stat.S_ISREG(st.st_mode):
        return False
    a = ctx.git(root, ["rev-parse", "HEAD:.gitignore"])
    b = ctx.git(root, ["hash-object", "--no-filters", "--", ".gitignore"])
    return a.ok and b.ok and bool(a.out.strip()) and a.out.strip() == b.out.strip()


def _worktree_paths(ctx, root):
    """Real paths of every worktree of the project (main included), or None when git cannot list them."""
    r = ctx.git(root, ["worktree", "list", "--porcelain", "-z"])
    if not r.ok:
        return None
    return [os.path.realpath(w["path"]) for w in _parse_worktrees(r.out) if w.get("path", "").startswith("/")]


def _class1_project(ctx, plan, name, root):
    why = refusal(root, None)
    if why:
        ctx.skip("build", "project folder is %s" % why)
        return
    try:
        rst = os.lstat(root)
        rfd = tidy._open_dir(root)
    except OSError:
        ctx.skip("build", "project folder cannot be read")
        return
    try:
        if not stat.S_ISDIR(rst.st_mode) or not (os.fstat(rfd).st_ino == rst.st_ino and os.fstat(rfd).st_dev == rst.st_dev):
            ctx.skip("build", "project folder changed while reading")
            return
        try:
            on_disk = set(tidy.nfc(x) for x in os.listdir(rfd))          # the REAL names: stat("build") would also find a tracked "Build" on a case-insensitive volume
        except OSError:
            ctx.skip("build", "project folder cannot be listed")
            return
        found = {}
        for nm in CLASS1_NAMES + NETWORK_NAMES:
            if tidy.nfc(nm) not in on_disk:
                continue
            try:
                found[nm] = os.stat(nm, dir_fd=rfd, follow_symlinks=False)
            except OSError:
                continue
        for nm in NETWORK_NAMES:
            if nm in found and stat.S_ISDIR(found[nm].st_mode):
                plan["network_kept"][nm] = plan["network_kept"].get(nm, 0) + 1
        names = [nm for nm in CLASS1_NAMES if nm in found]
        if not names:
            return
        if not tidy._is_git(root):
            ctx.skip("build", "project is not a git repository", len(names))
            return
        try:
            gd_ok = stat.S_ISDIR(os.stat(".git", dir_fd=rfd, follow_symlinks=False).st_mode)
        except OSError:
            gd_ok = False
        if not gd_ok:
            ctx.skip("build", "its .git is a file or link (the repository lives elsewhere): not trusted", len(names))
            return
        tracked_fold, tracked_gitignores, tracked_ok = _tracked(ctx, root)         # a tracked Build/ blocks build/ (case-folded)
        ign = _ignore_sources(ctx, root, names) if tracked_ok else None
        wts = _worktree_paths(ctx, root) if ign is not None else None
        gi_ok, negs = None, []
        if not tracked_ok or ign is None or wts is None:
            ctx.skip("build", "git could not be read", len(names))
            return
        for nm in names:
            with _guard(ctx, "build"):
                if ctx.expired():
                    plan["not_checked"].append("time limit reached; not every project was looked at")
                    return
                st = found[nm]
                if stat.S_ISLNK(st.st_mode):
                    ctx.skip("build", "is a symbolic link")
                    continue
                if not stat.S_ISDIR(st.st_mode):
                    ctx.skip("build", "not a folder")
                    continue
                if st.st_dev != rst.st_dev:
                    ctx.skip("build", "on another volume")
                    continue
                real = os.path.join(root, nm)
                if os.path.realpath(real) != real:
                    ctx.skip("build", "resolves outside the project")
                    continue
                if paths.fold(tidy.nfc(nm)) in tracked_fold or nm not in ign or not tidy._regen_ok(root, nm):
                    ctx.skip("build", "not rebuildable by the tidy rules (tracked, not git-ignored, or no stack file)")
                    continue
                if ign[nm] != ".gitignore" or ign[nm] not in tracked_gitignores:
                    plan["decide"].append({"cls": "build", "project": clean(name, 80), "path": clean(nm), "bytes": None,
                                           "reason": "ignored only by %s, not by the tracked root .gitignore: you decide" % clean(ign[nm], 60)})
                    continue
                if gi_ok is None:
                    gi_ok = _gitignore_committed(ctx, root)
                    negs = _read_negations(root)
                if gi_ok and _negation_reaches(negs, nm):
                    plan["decide"].append({"cls": "build", "project": clean(name, 80), "path": clean(nm), "bytes": None,
                                           "reason": ".gitignore re-includes something under it (a ! line): you decide"})
                    continue
                if not gi_ok:
                    plan["decide"].append({"cls": "build", "project": clean(name, 80), "path": clean(nm), "bytes": None,
                                           "reason": ".gitignore has uncommitted changes (or is a link): its rule is not trusted, you decide"})
                    continue
                if any(_inside(w, real) for w in wts):
                    plan["decide"].append({"cls": "build", "project": clean(name, 80), "path": clean(nm), "bytes": None, "reason": "a git worktree of this project lives inside it: you decide"})
                    continue
                if ctx.inuse.hit(real):
                    ctx.skip("build", "in use")
                    continue
                sz, newest, b = _measure(rfd, nm, st, rst.st_dev, ctx)
                if b.gitdir:
                    plan["decide"].append({"cls": "build", "project": clean(name, 80), "path": clean(nm), "bytes": None, "reason": "holds a git repository or worktree (a .git inside): you decide"})
                    continue
                if b.secret:
                    plan["decide"].append({"cls": "build", "project": clean(name, 80), "path": clean(nm), "bytes": sz, "reason": "holds a secret-looking file (.env, key, certificate): check it yourself"})
                    continue
                if not _complete(b):
                    ctx.skip("build", "could not be checked completely")
                    continue
                if ctx.now - newest < MIN_AGE_DAYS * 86400:
                    ctx.skip("build", "newer than %d days" % MIN_AGE_DAYS)
                    continue
                plan["items"].append(_item("build", name, clean(nm), sz, newest, ctx.now, "git-ignored, rebuildable, untouched %d days" % _age_days(newest, ctx.now),
                                           {"kind": "tree", "parent": root, "name": nm, "dev": rst.st_dev, "pino": rst.st_ino, "ino": st.st_ino, "root": root}))
    finally:
        os.close(rfd)


def _plist_workspace(dfd, name):
    """WorkspacePath of <DerivedData>/<name>/info.plist, or None (absent, not a plain small file, unreadable)."""
    try:
        efd = os.open(name, tidy._DIR_FLAGS, dir_fd=dfd)
    except OSError:
        return None
    try:
        try:
            fd = os.open("info.plist", os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=efd)
        except OSError:
            return None
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return None
            data = os.read(fd, PLIST_MAX + 1)
        finally:
            os.close(fd)
        if len(data) > PLIST_MAX:
            return None
        try:
            d = plistlib.loads(data)
        except Exception:
            return None
        w = d.get("WorkspacePath") if isinstance(d, dict) else None
        return w if isinstance(w, str) and w.startswith("/") and "\0" not in w else None
    finally:
        os.close(efd)


def _class1_derived(ctx, plan, roots):
    dd = str(derived_dir())
    if not os.path.lexists(dd):
        return
    if os.path.islink(dd):
        ctx.skip("derived", "DerivedData folder is a symbolic link")
        return
    real = os.path.realpath(dd)
    try:
        dst = os.lstat(real)
        dfd = tidy._open_dir(real)
    except OSError:
        ctx.skip("derived", "DerivedData cannot be read")
        return
    try:
        entries = []
        with os.scandir(dfd) as it:
            for e in it:
                try:
                    entries.append((e.name, e.stat(follow_symlinks=False)))
                except OSError:
                    ctx.skip("derived", "vanished while scanning")
        entries.sort(key=lambda x: x[0])
        for nm, st in entries:
            with _guard(ctx, "derived"):
                if ctx.expired():
                    plan["not_checked"].append("time limit reached; DerivedData was not fully looked at")
                    return
                if not stat.S_ISDIR(st.st_mode):
                    ctx.skip("derived", "not a folder" if not stat.S_ISLNK(st.st_mode) else "is a symbolic link")
                    continue
                if st.st_dev != dst.st_dev:
                    ctx.skip("derived", "on another volume")
                    continue
                ereal = os.path.join(real, nm)
                ws = _plist_workspace(dfd, nm)
                owner = None
                if ws:
                    wreal = os.path.realpath(ws)
                    for pn, pr in roots:
                        if _inside(wreal, pr):
                            owner = pn
                            break
                if ctx.inuse.hit(ereal):
                    ctx.skip("derived", "in use")
                    continue
                sz, newest, b = _measure(dfd, nm, st, dst.st_dev, ctx, 500_000, 10.0)
                if owner is None:
                    plan["decide"].append({"cls": "derived", "project": "-", "path": disp(ereal), "bytes": sz if _complete(b) else None,
                                           "reason": "its workspace is not inside a registered project (or has no info.plist)"})
                    continue
                if b.gitdir:
                    plan["decide"].append({"cls": "derived", "project": clean(owner, 80), "path": disp(ereal), "bytes": None, "reason": "holds a git repository or worktree (a .git inside): you decide"})
                    continue
                if b.secret:
                    plan["decide"].append({"cls": "derived", "project": clean(owner, 80), "path": disp(ereal), "bytes": sz, "reason": "holds a secret-looking file: check it yourself"})
                    continue
                if not _complete(b):
                    ctx.skip("derived", "could not be checked completely")
                    continue
                if ctx.now - newest < MIN_AGE_DAYS * 86400:
                    ctx.skip("derived", "newer than %d days" % MIN_AGE_DAYS)
                    continue
                plan["items"].append(_item("derived", owner, disp(ereal), sz, newest, ctx.now, "Xcode build data of a registered project, untouched %d days" % _age_days(newest, ctx.now),
                                           {"kind": "tree", "parent": real, "name": nm, "dev": dst.st_dev, "pino": dst.st_ino, "ino": st.st_ino, "root": real}))
    finally:
        os.close(dfd)


# ---------------------------------------------------------------- scan: simulators (class 2)
def _procs_running(ctx, names):
    """True / False, None when ps could not be asked (callers fail closed)."""
    r = ctx.tool(["ps", "-axo", "comm="], PS_T)
    if not r.ok:
        return None
    return any(os.path.basename(ln.strip()) in names for ln in r.out.split("\n"))


def _class2(ctx, plan):
    sd = str(xctest_set())
    if os.path.islink(sd):
        ctx.skip("simulator", "the XCTestDevices folder is a symbolic link")
        return
    if not os.path.isdir(sd):
        return
    sreal = os.path.realpath(sd)
    busy = _procs_running(ctx, ("xcodebuild", "simctl"))
    if busy is None:
        plan["not_checked"].append("simulators: could not tell whether xcodebuild or simctl is running")
        return
    if busy:
        ctx.skip("simulator", "xcodebuild or simctl is running (whole class skipped)")
        return
    r = ctx.tool(["xcrun", "simctl", "--set", sd, "list", "-j"], SIMCTL_T)
    if not r.ok:
        plan["not_checked"].append("simulators: xcrun simctl could not list the XCTestDevices set")
        return
    try:
        data = json.loads(r.out)
        devs = data["devices"]
        assert isinstance(devs, dict)
    except (ValueError, KeyError, AssertionError):
        plan["not_checked"].append("simulators: the simctl list was not understood")
        return
    try:
        sfd = tidy._open_dir(sreal)
        sst = os.fstat(sfd)
    except OSError:
        plan["not_checked"].append("simulators: the XCTestDevices folder cannot be read")
        return
    try:
        n = 0
        for runtime, lst in sorted(devs.items()):
            if not isinstance(lst, list):
                continue
            for d in lst:
                with _guard(ctx, "simulator"):
                    n += 1
                    if n > 500 or ctx.expired():
                        plan["not_checked"].append("simulators: more devices than the limit; the rest were not looked at")
                        return
                    if not isinstance(d, dict):
                        continue
                    udid, nm = d.get("udid"), clean(d.get("name", "?"), 60)
                    if not isinstance(udid, str) or not UDID_RE.fullmatch(udid):
                        ctx.skip("simulator", "device without a valid id")
                        continue
                    label = "XCTestDevices/%s (%s)" % (nm, udid[:8])
                    if d.get("isAvailable") is not True:
                        plan["decide"].append({"cls": "simulator", "project": "Xcode test devices", "path": label, "bytes": None, "reason": "unavailable device (its runtime is gone): you decide"})
                        continue
                    if d.get("state") != "Shutdown":
                        ctx.skip("simulator", "not shut down")
                        continue
                    try:
                        st = os.stat(udid, dir_fd=sfd, follow_symlinks=False)
                    except OSError:
                        ctx.skip("simulator", "data folder missing")
                        continue
                    if not stat.S_ISDIR(st.st_mode) or st.st_dev != sst.st_dev:
                        ctx.skip("simulator", "data folder is not a plain folder on this volume")
                        continue
                    if ctx.inuse.hit(os.path.join(sreal, udid)):
                        ctx.skip("simulator", "in use")
                        continue
                    sz, newest, b = _measure(sfd, udid, st, sst.st_dev, ctx, 500_000, 10.0)
                    if not _complete(b):
                        ctx.skip("simulator", "could not be checked completely")
                        continue
                    if ctx.now - newest < SIM_IDLE_DAYS * 86400:
                        ctx.skip("simulator", "used in the last day")
                        continue
                    plan["items"].append(_item("simulator", "Xcode test devices", label, sz, newest, ctx.now, "Shutdown test clone, idle %d days (simctl delete)" % _age_days(newest, ctx.now),
                                               {"kind": "sim", "udid": udid, "set": sd, "ino": st.st_ino}))
    finally:
        os.close(sfd)


# ---------------------------------------------------------------- scan: docker (class 3)
def _docker_state(ctx, plan):
    """(server major version or None). Adds not_checked lines when docker cannot be used. Read-only commands only."""
    r0 = ctx.tool(["docker", "info", "--format", "{{.ServerVersion}}"], DOCKER_INFO_T)
    if r0.missing:
        return None                                      # no docker installed: nothing to say
    if not r0.ok or not r0.out.strip():
        plan["not_checked"].append("Docker: the daemon is not running or did not answer within %d s" % DOCKER_INFO_T)
        return None
    host = os.environ.get("DOCKER_HOST")
    if not host:
        rc = ctx.tool(["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"], DOCKER_INFO_T)
        host = rc.out.strip() if rc.ok else ""
    if not host.startswith("unix://"):
        ctx.skip("docker", "the Docker endpoint is not a local unix socket (remote or unknown)")
        return None
    m = re.match(r"(\d+)\.", r0.out.strip())
    return int(m.group(1)) if m else 0


def _count_lines(r):
    return len([x for x in r.out.split("\n") if x.strip()]) if r.ok else None


def _class3(ctx, plan):
    if os.environ.get("SHIPMIRACLE_TEST") == "1":
        exe = _which("docker", _clean_path())
        if exe is None:
            return
        if not _is_test_shim(exe):
            plan["not_checked"].append("Docker: a test run never talks to the real Docker")
            return
    major = _docker_state(ctx, plan)
    if major is None:
        return
    exited = _count_lines(ctx.tool(["docker", "container", "ls", "--filter", "status=exited", "-q"], DOCKER_T))
    dangling = _count_lines(ctx.tool(["docker", "image", "ls", "--filter", "dangling=true", "-q"], DOCKER_T))
    rv = ctx.tool(["docker", "volume", "ls", "-q"], DOCKER_T)
    named = len([x for x in rv.out.split("\n") if x.strip() and not re.fullmatch(r"[0-9a-f]{64}", x.strip())]) if rv.ok else None
    plan["docker_kept"] = {"stopped_containers": exited, "named_volumes": named}
    plan["docker_dangling_images"] = dangling
    cmds = [(("docker", "image", "prune", "-f"), "dangling images only (never -a)")]
    bx = ctx.tool(["docker", "buildx", "inspect"], DOCKER_INFO_T)
    if bx.ok and re.search(r"(?m)^Driver:\s+docker\s*$", bx.out):
        cmds.append((("docker", "builder", "prune", "-f", "--filter", "until=168h"), "build cache older than 7 days"))
    else:
        ctx.skip("docker", "build cache not pruned: the current builder is not the local default (or could not be told)")
    rd = ctx.tool(["docker", "volume", "ls", "-q", "--filter", "dangling=true"], DOCKER_T)       # unused volumes: never pruned unattended (may be a removed database container's data)
    unused = _count_lines(rd)
    plan["docker_kept"]["unused_volumes"] = unused
    if unused:
        plan["decide"].append({"cls": "docker", "project": "Docker", "path": "%d unused volume(s)" % unused, "bytes": None,
                               "reason": "not used by any container, but may hold a removed container's data (a database): look with `docker volume ls -f dangling=true` and remove by hand"})
    elif unused is None:
        plan["not_checked"].append("Docker: the unused volumes could not be listed")
    for argv, why in cmds:
        label = " ".join(argv)
        plan["items"].append(_item("docker", "Docker", label, 0, 0, ctx.now, why, {"kind": "docker", "argv": list(argv)}, size_known=False))


# ---------------------------------------------------------------- scan: worktrees (class 4)
def _default_ref(ctx, root):
    r = ctx.git(root, ["symbolic-ref", "-q", "refs/remotes/origin/HEAD"])
    if r.ok:
        ref = r.out.strip()
        b = ref[len("refs/remotes/origin/"):] if ref.startswith("refs/remotes/origin/") else ""
        if b and BRANCH_RE.fullmatch(b) and ".." not in b:
            return "refs/remotes/origin/" + b
    for b in ("main", "master"):
        if ctx.git(root, ["rev-parse", "--verify", "-q", "refs/remotes/origin/" + b]).ok:
            return "refs/remotes/origin/" + b
    return None


def _parse_worktrees(text):
    """Records of `git worktree list --porcelain -z`: fields end with NUL, a record ends with an empty field (paths may hold any character but NUL)."""
    out, cur = [], None
    for ln in text.split("\0"):
        if not ln:
            if cur:
                out.append(cur)
            cur = None
            continue
        k, _, v = ln.partition(" ")
        if k == "worktree":
            if cur:
                out.append(cur)
            cur = {"path": v}
        elif cur is not None:
            cur[k] = v if v else True
    if cur:
        out.append(cur)
    return out


def _gitdir_of(wt_real, root):
    """True when wt/.git is a plain file whose gitdir points into <root>/.git/worktrees/ (a linked worktree of this project)."""
    p = os.path.join(wt_real, ".git")
    try:
        st = os.lstat(p)
        if not stat.S_ISREG(st.st_mode) or st.st_size > 4096:
            return False
        with open(p, "rb") as f:
            first = f.readline(4096).decode("utf-8", "replace").strip()
    except OSError:
        return False
    if not first.startswith("gitdir:"):
        return False
    gd = os.path.realpath(first[len("gitdir:"):].strip())
    return _inside(gd, os.path.join(root, ".git", "worktrees")) and paths.fold(gd) != paths.fold(os.path.join(root, ".git", "worktrees"))


def _wt_state(ctx, root, real, sha, inuse, check_head=False):
    """The 'is this worktree really nothing but rebuildable leftovers' verdict, from git itself and the folder: ("ok", "") | ("skip", why) | ("decide", why).
    Nothing here trusts config or index flags: the status is asked with untracked files forced on and the user's/global excludes off; an assume-unchanged or skip-worktree
    flag in the index (it can hide edits from git status) sends the worktree to the owner; every ignored top-level entry must be a regenerable folder (tidy's rule incl.
    its stack marker), free of secret-looking files and of any .git, at least 7 days old (max of mtime and ctime) and measured completely, else it may be the only copy.
    Git filter drivers of the repository are blanked for the status call. Returns a third value: the signature of the ignored entries (name, inode, newest time, size), which
    the removal compares again."""
    if os.path.lexists(os.path.join(real, ".gitmodules")):          # before ANY git status in it: a submodule's own config could run commands
        return "decide", "it has submodules (.gitmodules): git status would enter them; you decide", None
    if check_head:
        h = ctx.git(real, ["rev-parse", "HEAD"])
        if not h.ok or h.out.strip() != sha:
            return "skip", "HEAD moved", None
    lv = ctx.git(real, ["ls-files", "-v"])
    if not lv.ok:
        return "skip", "git ls-files failed", None
    for ln in lv.out.split("\n"):
        if ln[:1] and (ln[0].islower() or ln[0] == "S"):
            return "decide", "an index flag (assume-unchanged or skip-worktree) can hide edits from git: you decide", None
    fl = ctx.filter_names(real, root)
    if fl is None:
        return "decide", "a git filter driver is configured with an unusual name (it could run a command during git status): you decide", None
    st = ctx.git(real, ["status", "--porcelain", "--untracked-files=all", "--ignored"], filters=fl)
    if not st.ok:
        return "skip", "git status failed", None
    tops, sig = set(), []
    for ln in st.out.split("\n"):
        if not ln.strip():
            continue
        if not ln.startswith("!! "):
            return "skip", "has uncommitted or untracked changes", None
        tops.add(ln[3:].split("/", 1)[0])
    if tops:
        try:
            wfd = tidy._open_dir(real)
        except OSError:
            return "skip", "cannot be read", None
        try:
            wst = os.fstat(wfd)
            negs = _read_negations(real)
            for top in sorted(tops):
                if _negation_reaches(negs, top):
                    return "decide", "merged and clean, but its .gitignore re-includes something under an ignored folder (a ! line): you decide", None
                if top not in WT_REGEN:
                    return "decide", "merged and clean, but it holds ignored files that may be the only copy", None
                try:
                    est = os.stat(top, dir_fd=wfd, follow_symlinks=False)
                except OSError:
                    return "decide", "merged and clean, but it holds ignored files that may be the only copy", None
                if not stat.S_ISDIR(est.st_mode) or est.st_dev != wst.st_dev or not tidy._regen_ok(real, top):
                    return "decide", "merged and clean, but it holds ignored files that may be the only copy", None
                sz, newest, b = _measure(wfd, top, est, wst.st_dev, ctx, 500_000, 10.0)
                if b.secret or not _complete(b) or ctx.now - newest < MIN_AGE_DAYS * 86400:
                    return "decide", "merged and clean, but it holds ignored files that may be the only copy", None
                sig.append((top, est.st_ino, int(newest), sz))
        finally:
            os.close(wfd)
    if inuse.hit(real):
        return "skip", "in use", None
    return "ok", "", tuple(sorted(sig))


def _class4_project(ctx, plan, name, root):
    gitp = os.path.join(root, ".git")
    try:
        if not stat.S_ISDIR(os.lstat(gitp).st_mode):
            return
    except OSError:
        return
    r = ctx.git(root, ["worktree", "list", "--porcelain", "-z"])
    if not r.ok:
        plan["not_checked"].append("worktrees of %s: git could not list them" % clean(name, 60))
        return
    wts = _parse_worktrees(r.out)
    if len(wts) <= 1:
        return
    dref = _default_ref(ctx, root)
    try:
        fetch_age = _age_days(os.lstat(os.path.join(gitp, "FETCH_HEAD")).st_mtime, ctx.now)
    except OSError:
        fetch_age = None
    for w in wts[1:]:
        with _guard(ctx, "worktree"):
            if ctx.expired():
                plan["not_checked"].append("time limit reached; not every worktree was looked at")
                return
            path = w.get("path", "")
            if not path.startswith("/") or any(ord(c) < 32 for c in path) or path.startswith('"'):
                ctx.skip("worktree", "odd path")
                continue
            if w.get("bare") or w.get("detached") or not str(w.get("branch", "")).startswith("refs/heads/"):
                ctx.skip("worktree", "detached HEAD or bare")
                continue
            if w.get("locked"):
                ctx.skip("worktree", "locked")
                continue
            if w.get("prunable"):
                ctx.skip("worktree", "folder is missing (prunable): left to git")
                continue
            if not os.path.isdir(path) or os.path.islink(path):
                ctx.skip("worktree", "not a plain folder")
                continue
            real = os.path.realpath(path)
            if paths.fold(real) == paths.fold(root):
                continue
            sha = str(w.get("HEAD", ""))
            if not SHA_RE.fullmatch(sha):
                ctx.skip("worktree", "no commit id")
                continue
            label = disp(real) if not _inside(real, root) else clean(os.path.relpath(real, root))
            branch = clean(str(w.get("branch"))[len("refs/heads/"):], 60)
            why = refusal(real, None)
            if why:
                ctx.skip("worktree", "is %s" % why)
                continue
            if not _gitdir_of(real, root):
                ctx.skip("worktree", "its .git file does not point into this project")
                continue
            if dref is None:
                ctx.skip("worktree", "no origin default branch known (nothing to compare with)")
                continue
            anc = ctx.git(root, ["merge-base", "--is-ancestor", sha, dref])
            if anc.timed_out or anc.missing or anc.rc not in (0, 1):
                ctx.skip("worktree", "merge check failed")
                continue
            if anc.rc == 1:
                ctx.skip("worktree", "not merged into origin/%s as of the last fetch" % dref.rsplit("/", 1)[-1])
                continue
            verdict, why, sig = _wt_state(ctx, root, real, sha, ctx.inuse)
            if verdict == "decide":
                plan["decide"].append({"cls": "worktree", "project": clean(name, 80), "path": label, "bytes": None, "reason": why})
                continue
            if verdict != "ok":
                ctx.skip("worktree", why)
                continue
            lg = ctx.git(root, ["log", "-1", "--format=%ct %at", sha])
            try:
                newest_commit = max(int(x) for x in lg.out.split())
            except ValueError:
                ctx.skip("worktree", "commit time unknown")
                continue
            if not lg.ok or ctx.now - newest_commit < WT_RECENT_DAYS * 86400:
                ctx.skip("worktree", "a commit from the last %d days" % WT_RECENT_DAYS)
                continue
            try:
                pfd = tidy._open_dir(os.path.dirname(real))
            except OSError:
                ctx.skip("worktree", "parent folder cannot be read")
                continue
            try:
                wst = os.stat(os.path.basename(real), dir_fd=pfd, follow_symlinks=False)
                sz, newest, b = _measure(pfd, os.path.basename(real), wst, wst.st_dev, ctx, 500_000, 10.0)
            except OSError:
                ctx.skip("worktree", "cannot be read")
                continue
            finally:
                os.close(pfd)
            fetched = "last fetch %d days ago" % fetch_age if fetch_age is not None else "last fetch unknown"
            plan["items"].append(_item("worktree", name, "worktree %s (branch %s)" % (label, branch), sz if _complete(b) else 0, newest, ctx.now,
                                       "merged into origin/%s (%s), clean, nothing but rebuildable ignored files (removed with it); branch is kept" % (dref.rsplit("/", 1)[-1], fetched),
                                       {"kind": "worktree", "root": root, "path": real, "ino": wst.st_ino, "dev": wst.st_dev, "sha": sha, "dref": dref, "sig": sig}, size_known=_complete(b)))


# ---------------------------------------------------------------- scan: everything
def scan(ctx=None, classes=CLASS_ORDER) -> dict:
    """Read-only. Returns {"items": [...candidates], "decide": [...], "skipped": {...}, "not_checked": [...], "network_kept": {...}, ...} (plain data; keys starting with _ are private)."""
    ctx = ctx or Context()
    plan = {"items": [], "decide": [], "not_checked": [], "network_kept": {}, "docker_kept": None, "docker_dangling_images": None, "stopped_by": None}
    roots, note = registered_projects()
    if note:
        plan["not_checked"].append(note)
    if ctx.inuse is None:
        ctx.inuse = snapshot_inuse(ctx)
    if not ctx.inuse.ok:
        plan["not_checked"].append("lsof could not list open files, so every item counts as in use: nothing can be deleted")
    try:
        ctx.check()
        if "build" in classes:
            for name, root in roots:
                ctx.check()
                with _guard(ctx, "build"):
                    _class1_project(ctx, plan, name, root)
        if "derived" in classes and roots:
            with _guard(ctx, "derived"):
                _class1_derived(ctx, plan, roots)
        if "simulator" in classes:
            ctx.check()
            with _guard(ctx, "simulator"):
                _class2(ctx, plan)
        if "worktree" in classes:
            for name, root in roots:
                ctx.check()
                with _guard(ctx, "worktree"):
                    _class4_project(ctx, plan, name, root)
        if "docker" in classes:
            ctx.check()
            _class3(ctx, plan)
    except Aborted as e:
        plan["stopped_by"] = str(e)
        plan["not_checked"].append(str(e))
    plan["roots"] = [r for _, r in roots]
    plan["items"].sort(key=lambda i: (CLASS_ORDER.index(i["cls"]), i["project"], i["path"]))
    _apply_caps(ctx, plan)
    plan["skipped"] = dict(ctx.skipped)
    return plan


def _apply_caps(ctx, plan) -> None:
    n = total = 0
    for it in plan["items"]:
        if n >= MAX_ITEMS or total + it["bytes"] > MAX_BYTES:
            it["status"] = "cap"
            ctx.skip(it["cls"], "cap reached (%d items / %d GiB per run)" % (MAX_ITEMS, MAX_BYTES // 1024 ** 3))
            continue
        n += 1
        total += it["bytes"]


# ---------------------------------------------------------------- delete
def _rm_children(fd, dev, ctx, counter, depth=0):
    if depth > MAX_DEPTH:
        raise OSError("folder is nested too deep")
    with os.scandir(fd) as it:
        entries = [(e.name, e.stat(follow_symlinks=False)) for e in it]
    kinds = {}
    for nm, st in entries:                       # nothing in this folder is touched before every name is checked: a git folder or secret-looking file that appeared after the scan stops the item
        kinds[nm.lower()] = st.st_mode
        if nm.lower() == ".git" or tidy._secret(nm) or (nm.lower().endswith(".git") and _gitdir_file(fd, nm, st)):
            raise OSError("a .git or secret-looking file appeared since the scan; left alone")
    if _looks_bare(kinds):
        raise OSError("a git directory appeared since the scan; left alone")
    for nm, st in entries:
        counter[0] += 1
        if counter[0] & 0xFF == 0:
            ctx.check()
        if stat.S_ISDIR(st.st_mode):
            if st.st_dev != dev:
                raise OSError("another volume inside; left alone")
            cfd = os.open(nm, tidy._DIR_FLAGS, dir_fd=fd)
            try:
                cst = os.fstat(cfd)
                if cst.st_ino != st.st_ino or cst.st_dev != st.st_dev:
                    raise OSError("folder changed while deleting")
                _rm_children(cfd, dev, ctx, counter, depth + 1)
            finally:
                os.close(cfd)
            os.rmdir(nm, dir_fd=fd)
        else:
            os.unlink(nm, dir_fd=fd)


def rm_tree(parent_path, name, dev, pino, ino, ctx) -> None:
    """Delete parent/name: fd based, never through a link, never into another volume; (device, inode) of both are compared with the scan first."""
    pfd = tidy._open_dir(parent_path)
    try:
        pst = os.fstat(pfd)
        if pst.st_ino != pino or pst.st_dev != dev:
            raise OSError("the parent folder changed since the scan")
        st = os.stat(name, dir_fd=pfd, follow_symlinks=False)
        if not stat.S_ISDIR(st.st_mode) or st.st_ino != ino or st.st_dev != dev:
            raise OSError("the item changed since the scan")
        fd = os.open(name, tidy._DIR_FLAGS, dir_fd=pfd)
        try:
            fst = os.fstat(fd)
            if fst.st_ino != ino or fst.st_dev != dev:
                raise OSError("the item changed since the scan")
            _rm_children(fd, dev, ctx, [0])
        finally:
            os.close(fd)
        os.rmdir(name, dir_fd=pfd)
    finally:
        os.close(pfd)


def audit(ctx, it, result) -> None:
    """One JSON line per deletion. SafetyError / OSError when it cannot be written (the caller then stops deleting: fail closed)."""
    d = state.ensure_dir(cleanup_dir())
    p = d / "audit.log"
    paths.guard_real_write(p, "cleanup audit")
    try:
        if os.lstat(p).st_size >= AUDIT_MAX:
            os.replace(p, d / "audit.log.1")
    except FileNotFoundError:
        pass
    fd = os.open(str(p), os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(fd, 0o600)
        line = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ctx.now)), "class": it["cls"], "project": it["project"], "path": it["path"],
                "bytes": it["bytes"] if it["bytes_known"] else None, "reason": it["reason"], "result": result}
        os.write(fd, (json.dumps(line, sort_keys=True) + "\n").encode("utf-8"))
    finally:
        os.close(fd)


def _scrub(text, n=120) -> str:
    """Text from a tool for the report: cleaned, and every home path replaced by ~."""
    t = str(text)
    for h in sorted(_homes() + [str(paths.home())], key=len, reverse=True):
        t = t.replace(h.rstrip("/") + "/", "~/").replace(h, "~")
    return clean(t, n)


def _parse_reclaimed(text) -> int:
    m = RECLAIM_RE.search(text or "")
    return int(float(m.group(1)) * _UNITS.get(m.group(2).upper(), 1)) if m else 0


def _do_item(ctx, it, roots):
    """Delete one candidate. Returns bytes freed. Raises OSError / SafetyError / ShipmiracleError on refusal or failure."""
    a = it["_act"]
    if a["kind"] == "tree":
        real = os.path.join(os.path.realpath(a["parent"]), a["name"])
        why = refusal(real, roots + [os.path.realpath(str(derived_dir()))])
        if why:
            raise SafetyError("refused: %s" % why)
        if os.path.realpath(real) != real:
            raise SafetyError("refused: the path now resolves elsewhere")
        rm_tree(a["parent"], a["name"], a["dev"], a["pino"], a["ino"], ctx)
        return it["bytes"]
    if a["kind"] == "sim":
        if os.path.realpath(a["set"]) != os.path.realpath(str(xctest_set())) or a["set"] != str(xctest_set()):
            raise SafetyError("refused: not the XCTestDevices set")
        why = refusal(os.path.realpath(a["set"]), [os.path.realpath(os.path.dirname(a["set"]))], strict_inside=False)
        if why:
            raise SafetyError("refused: %s" % why)
        r = ctx.tool(["xcrun", "simctl", "--set", a["set"], "delete", a["udid"]], SIMCTL_T)
        if not r.ok:
            raise OSError("simctl delete failed")
        return it["bytes"]
    if a["kind"] == "docker":
        r = ctx.tool(a["argv"], DOCKER_T)
        if not r.ok:
            raise OSError("docker command failed")
        return _parse_reclaimed(r.out)
    if a["kind"] == "worktree":
        root, real = a["root"], a["path"]
        why = refusal(real, None)
        if why:
            raise SafetyError("refused: %s" % why)
        st = os.lstat(real)
        if stat.S_ISLNK(st.st_mode) or st.st_ino != a["ino"] or st.st_dev != a["dev"] or os.path.realpath(real) != real or not _gitdir_of(real, root):
            raise SafetyError("refused: the worktree changed since the scan")
        fresh = snapshot_inuse(ctx)                      # M4: everything is asked again right before the removal; any change aborts this item
        if not fresh.ok:
            raise OSError("lsof could not list open files; the worktree is left alone")
        anc = ctx.git(root, ["merge-base", "--is-ancestor", a["sha"], a["dref"]])
        if not anc.ok:
            raise OSError("the worktree is no longer proven merged; left alone")
        verdict, why, sig = _wt_state(ctx, root, real, a["sha"], fresh, check_head=True)
        if verdict != "ok":
            raise OSError("the worktree changed since the scan (%s); left alone" % why)
        if sig != a.get("sig"):
            raise OSError("the worktree's ignored entries changed since the scan; left alone")
        fl = ctx.filter_names(real, root)
        if fl is None:
            raise OSError("a git filter driver with an unusual name is configured; left alone")
        r = ctx.git(root, ["worktree", "remove", real], filters=fl)
        if not r.ok:
            raise OSError("git worktree remove refused (it is not clean enough): %s" % _scrub(r.err.strip().split("\n")[0] if r.err.strip() else ""))
        ctx.git(root, ["worktree", "prune"])
        return it["bytes"]
    raise SafetyError("unknown item kind")


def execute(ctx, plan) -> dict:
    """Delete the candidates of `plan` (callers have already decided this run may delete). Updates each item's status and returns {"bytes","count","failed"}.
    Before each deletion a "deleting" line is written to the audit log; when that cannot be written nothing more is deleted. Never raises after a deletion."""
    if os.environ.get("SHIPMIRACLE_TEST") == "1":
        paths.assert_home_writable("cleanup")
    ensure_state_writable()
    freed = count = failed = 0
    for it in plan["items"]:
        if it["status"] != "candidate":
            continue
        try:
            ctx.check()
        except Aborted as e:
            plan["stopped_by"] = str(e)
            plan["not_checked"].append(str(e))
            break
        if count >= MAX_ITEMS or freed + it["bytes"] > MAX_BYTES:
            it["status"] = "cap"
            ctx.skip(it["cls"], "cap reached (%d items / %d GiB per run)" % (MAX_ITEMS, MAX_BYTES // 1024 ** 3))
            continue
        try:
            audit(ctx, it, "deleting")
        except Exception:
            it["status"] = "failed"
            it["error"] = "the audit log could not be written, so nothing was deleted"
            failed += 1
            plan["not_checked"].append("the audit log could not be written: deleting stopped")
            break
        try:
            got = _do_item(ctx, it, plan["roots"])
        except Aborted as e:
            it["status"] = "failed"
            it["error"] = "stopped part-way (rebuildable data; it may be half deleted)"
            plan["stopped_by"] = str(e)
            plan["not_checked"].append(str(e))
            failed += 1
            _try_audit(ctx, it, "stopped")
            break
        except (OSError, ShipmiracleError) as e:
            it["status"] = "failed"
            it["error"] = _scrub(e.strerror if isinstance(e, OSError) and e.strerror and not str(e).startswith("git ") else str(e))
            failed += 1
            _try_audit(ctx, it, "failed")
            continue
        except Exception as e:                       # never crash after a deletion may have happened: the report must still be written
            it["status"] = "failed"
            it["error"] = "unexpected error (%s)" % type(e).__name__
            failed += 1
            _try_audit(ctx, it, "failed")
            continue
        it["status"] = "freed"
        if it["cls"] == "docker":
            it["bytes"], it["bytes_known"] = got, True
        freed += it["bytes"]
        count += 1
        try:
            audit(ctx, it, "deleted")
        except Exception:
            plan["not_checked"].append("the audit log could not be written: deleting stopped")
            break
    return {"bytes": freed, "count": count, "failed": failed}


def ensure_state_writable() -> None:
    """The state folder and the audit log must be writable BEFORE anything is deleted (SafetyError / OSError otherwise)."""
    state.ensure_root()
    d = state.ensure_dir(cleanup_dir())
    p = d / "audit.log"
    paths.guard_real_write(p, "cleanup audit")
    fd = os.open(str(p), os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    os.close(fd)


def _try_audit(ctx, it, result) -> None:
    try:
        audit(ctx, it, result)
    except (OSError, ShipmiracleError):
        pass


# ---------------------------------------------------------------- report
def _public_item(it) -> dict:
    d = {k: v for k, v in it.items() if not k.startswith("_")}
    if not d.get("bytes_known", True):
        d["bytes"] = None
    d.pop("bytes_known", None)
    d.pop("newest", None)
    return d


def build_report(ctx, plan, mode, executed=None, note=None) -> dict:
    """The plain-data report. mode: preview | deleted. Names are cleaned already; no absolute home path, no contents, no environment."""
    done = [i for i in plan["items"] if i["status"] == "freed"] if mode == "deleted" else [i for i in plan["items"] if i["status"] == "candidate"]
    failed = [i for i in plan["items"] if i["status"] == "failed"]
    capped = [i for i in plan["items"] if i["status"] == "cap"]
    total = sum(i["bytes"] for i in done if i.get("bytes_known", True))
    unknown = sum(1 for i in done if not i.get("bytes_known", True))
    rep = {"date": time.strftime("%Y-%m-%d %H:%M", time.localtime(ctx.now)), "weekday": time.strftime("%a", time.localtime(ctx.now)), "mode": mode, "note": note,
           "total_bytes": total, "total_items": len(done), "items_unknown_size": unknown,
           "items": [_public_item(i) for i in done], "failed": [_public_item(i) for i in failed], "cap_reached": len(capped),
           "decide": [dict(d, bytes=d.get("bytes")) for d in plan["decide"]], "skipped": dict(sorted(ctx.skipped.items())),
           "not_checked": list(dict.fromkeys(plan["not_checked"])), "network_kept": dict(plan["network_kept"]),
           "docker_kept": plan.get("docker_kept"), "duration_s": round(time.monotonic() - ctx.t0, 1)}
    rep["digest"] = digest(rep)
    return rep


def digest(rep) -> str:
    verb = "freed" if rep["mode"] == "deleted" else "could free"
    n = len(rep["decide"])
    tail = ", %d need a decision" % n if n else ""
    pv = " (preview)" if rep["mode"] != "deleted" else ""
    return "Cleanup %s%s: %s %s (%d items)%s" % (rep["weekday"], pv, verb, human_bytes(rep["total_bytes"]), rep["total_items"], tail)


def render_md(rep) -> str:
    L = ["# Cleanup report", "", "Date: %s" % rep["date"], "Mode: %s" % rep["mode"]]
    if rep.get("note"):
        L.append(rep["note"])
    L.append("Total: %s in %d items%s" % (human_bytes(rep["total_bytes"]), rep["total_items"], " (+%d with a size known only after the run)" % rep["items_unknown_size"] if rep["items_unknown_size"] else ""))
    if any(i["cls"] == "worktree" for i in rep["items"]):
        L.append("Note: removing a worktree deletes its whole folder, including the ignored regenerable folders inside it (node_modules, .venv, Pods, build ...); the branch is kept.")
    L += ["", "## Freed" if rep["mode"] == "deleted" else "## Would free"]
    if not rep["items"]:
        L.append("- nothing")
    for i in rep["items"]:
        age = ", %d days old" % i["age_days"] if i.get("age_days") is not None else ""
        L.append("- %s | %s | %s | %s%s" % (i["project"], CLASS_TITLE.get(i["cls"], i["cls"]), i["path"], human_bytes(i["bytes"]) if i["bytes"] is not None else "size unknown", age))
    if rep["failed"]:
        L += ["", "## Failed (nothing more was done to these)"]
        for i in rep["failed"]:
            L.append("- %s | %s | %s: %s" % (i["project"], CLASS_TITLE.get(i["cls"], i["cls"]), i["path"], i.get("error", "failed")))
    L += ["", "## Needs your decision"]
    if not rep["decide"]:
        L.append("- nothing")
    for d in rep["decide"]:
        L.append("- %s | %s | %s | %s: %s" % (d["project"], CLASS_TITLE.get(d["cls"], d["cls"]), d["path"], human_bytes(d["bytes"]) if d.get("bytes") is not None else "size unknown", d["reason"]))
    L += ["", "## Skipped (safe reasons)"]
    sk = dict(rep["skipped"])
    for k, v in sk.items():
        L.append("- %s: %d" % (k, v))
    for k, v in rep["network_kept"].items():
        L.append("- %s folders kept (rebuild needs network): %d" % (k, v))
    dk = rep.get("docker_kept")
    if dk:
        if dk.get("stopped_containers") is not None:
            L.append("- Docker stopped containers kept: %d" % dk["stopped_containers"])
        if dk.get("named_volumes") is not None:
            L.append("- Docker named volumes kept: %d" % dk["named_volumes"])
        if dk.get("unused_volumes"):
            L.append("- Docker unused volumes kept (never pruned unattended): %d; see `docker volume ls -f dangling=true`" % dk["unused_volumes"])
    if not sk and not rep["network_kept"] and not dk:
        L.append("- nothing")
    L += ["", "## Not checked"]
    L += ["- " + clean(x, 200) for x in rep["not_checked"]] or ["- nothing"]
    return "\n".join(L) + "\n"


def write_outputs(ctx, rep) -> None:
    """last.md and runs.json (atomic, 0600). Only called by --run and --scheduled."""
    d = state.ensure_dir(cleanup_dir()) if state.ensure_root() else None
    state.atomic_write(d / "last.md", render_md(rep).encode("utf-8"))
    runs = _read_runs()
    runs.append({"ts": int(ctx.now), "mode": rep["mode"], "bytes": rep["total_bytes"], "items": rep["total_items"], "failed": len(rep["failed"]), "decide": len(rep["decide"]),
                 "cap_reached": rep["cap_reached"], "skipped": sum(rep["skipped"].values()), "duration_s": rep["duration_s"], "digest": rep["digest"]})
    state.atomic_write(d / "runs.json", (json.dumps({"v": 1, "runs": runs[-RUNS_KEEP:]}, indent=1, sort_keys=True) + "\n").encode("utf-8"))


def _read_runs():
    try:
        raw = state.read_bytes_nofollow(cleanup_dir() / "runs.json")
        d = json.loads(raw.decode("utf-8"))
        r = d.get("runs") if isinstance(d, dict) else None
        return [x for x in r if isinstance(x, dict)] if isinstance(r, list) else []
    except (OSError, ValueError, ShipmiracleError):
        return []


# ---------------------------------------------------------------- host check, schedule, CLI
def host_busy() -> bool:
    """True when `bin/shipm-watch host --heavy-ok` says the Mac is busy (or cannot be asked: fail closed)."""
    seam = os.environ.get("SHIPMIRACLE_CLEANUP_HOST") if os.environ.get("SHIPMIRACLE_TEST") == "1" else None     # tests only: busy | idle
    if seam in ("busy", "idle"):
        return seam == "busy"
    exe = str(paths.workspace_dir() / "bin" / "shipm-watch")
    if not os.access(exe, os.X_OK):
        return True
    r = run_tool([exe, "host", "--heavy-ok"], HOST_T, inherit_env=True, _skip_check=True)
    return not r.ok


SCHEDULE_LABEL = "com.shipmiracle.cleanup"
SCHEDULE_ROW = 9                         # the install manifest groups launchd jobs under row 9 (the awake guard row), so `shipm uninstall` reverses them with the daily job


def _owner_only(what: str) -> None:
    """Refuse inside a Claude Code chat: CLAUDECODE (paths.require_owner) or an SDK entrypoint. The test seam is the whole-sandbox rule of paths.sandboxed()."""
    paths.require_owner(what)
    ep = (os.environ.get("CLAUDE_CODE_ENTRYPOINT") or "").strip().lower()
    if ep.startswith("sdk-") and not (paths.sandboxed() and os.environ.get("SHIPMIRACLE_ENFORCE_OWNER") != "1"):
        raise SafetyError("%s is for the owner in a terminal, not inside a Claude Code chat (CLAUDE_CODE_ENTRYPOINT=%s)" % (what, ep[:30]))


def _plist_label(path):
    """Label of a plist file we may read (regular file, not a link), else None."""
    try:
        d = plistlib.loads(state.read_bytes_nofollow(path))
    except (OSError, ValueError, ShipmiracleError, plistlib.InvalidFileException):
        return None
    return d.get("Label") if isinstance(d, dict) else None


def _precreate_log(logdir) -> None:
    """launchd creates its log file 0644 whatever the umask: make it first, 0600 (never through a link), so launchd appends to our file."""
    f = os.path.join(str(logdir), "launchd-cleanup.log")
    fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        st = os.fstat(fd)
        if stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid():
            os.fchmod(fd, 0o600)
    finally:
        os.close(fd)


_PLIST_KEYS = frozenset(["Label", "ProgramArguments", "EnvironmentVariables", "StartCalendarInterval", "StandardOutPath", "StandardErrorPath"])


def render_schedule_plist(label, engine) -> bytes:
    """The launchd job as bytes, built with plistlib from the dict that templates/launchd/<label>.plist.in describes (the template stays the source of truth for the keys
    and values; its @WS@ / @STATE@ are replaced in the PARSED strings, so a folder name with & < > or a quote cannot add or change a key). The whole key set and every value
    are checked against what the job must be before anything is returned (UsageError otherwise)."""
    tpl = Path(engine) / "templates" / "launchd" / (label + ".plist.in")
    try:
        d = plistlib.loads(tpl.read_bytes())
    except (OSError, ValueError, plistlib.InvalidFileException):
        raise UsageError("launchd template %s not found or not a valid plist in the engine" % tpl.name)
    ws, st = str(engine), str(paths.state_dir())

    def sub(v):
        if isinstance(v, str):
            return re.sub(r"@(WS|STATE)@", lambda m: ws if m.group(1) == "WS" else st, v)
        if isinstance(v, list):
            return [sub(x) for x in v]
        if isinstance(v, dict):
            return {k: sub(x) for k, x in v.items()}
        return v
    d = sub(d)
    log = st + "/v1/logs/launchd-cleanup.log"
    ev, cal = d.get("EnvironmentVariables"), d.get("StartCalendarInterval")
    ok = (isinstance(d, dict) and set(d) == _PLIST_KEYS and d["Label"] == label and d["ProgramArguments"] == [ws + "/bin/shipm", "cleanup", "--scheduled"]
          and isinstance(ev, dict) and list(ev) == ["PATH"] and isinstance(ev["PATH"], str) and ev["PATH"].startswith("/")
          and cal == {"Weekday": 4, "Hour": 3, "Minute": 0} and d["StandardOutPath"] == log and d["StandardErrorPath"] == log)
    if not ok:
        raise UsageError("the cleanup launchd template does not describe the expected job (keys, program, schedule or log paths differ): nothing written")
    return plistlib.dumps(d, fmt=plistlib.FMT_XML, sort_keys=False)


def schedule(on: bool) -> None:
    """`shipm cleanup schedule on|off`: the weekly launchd job (Thursday 03:00 local time, `shipm cleanup --scheduled`). macOS only; owner only (refused inside a chat).
    `on` renders templates/launchd/com.shipmiracle.cleanup.plist.in with rows.render_plist, writes ~/Library/LaunchAgents/com.shipmiracle.cleanup.plist (0644, atomic, never
    through a link), records the write and the load in the install manifest (so `shipm uninstall` removes both) and bootstraps it; nothing runs at once (no kickstart).
    `off` boots it out, deletes the plist when it is ours, and forgets the manifest steps. Both are idempotent. It never changes cleanup.enabled or cleanup.delete."""
    from . import cli, platform as aplat
    if aplat.kind() != "macos":
        raise UsageError("shipm cleanup schedule: macOS only in 0.1.4")
    _owner_only("shipm cleanup schedule")
    from .setup import call, guard_home, manifest, rows, tool
    guard_home()
    if tool("launchctl") is None:
        raise UsageError("launchctl not found: nothing done")
    label, plist = SCHEDULE_LABEL, rows._plist(SCHEDULE_LABEL)
    dom = "gui/%d" % os.getuid()
    if os.path.islink(str(plist.parent)):
        raise SafetyError("%s is a symlink: refusing to write a launchd job through it" % plist.parent)
    cur = manifest.sha_file(plist)                       # None = absent; "link:..." / "dir" are refused below
    if cur is not None and (cur == "dir" or cur.startswith("link:")):
        raise SafetyError("%s is a link or a folder, not a plist file: left alone" % plist)
    if cur is not None and _plist_label(plist) != label:
        raise UsageError("%s exists and is not the Shipmiracle cleanup job: left alone" % plist)
    loaded = rows._loaded(label)

    def mine():
        return [s for s in manifest.load()["steps"] if s.get("action") in ("file_write", "launchd") and os.path.normpath(str(s.get("path"))) == os.path.normpath(str(plist))]

    def forget(actions):
        for s in mine():
            if s.get("action") in actions:
                manifest.drop(s["id"])

    if not on:
        if loaded:
            rc, _, _ = call("launchctl", ["bootout", "%s/%s" % (dom, label)])
            if rc != 0:
                raise UsageError("launchctl bootout %s failed (exit %d): the plist was left in place" % (label, rc))
        if cur is not None:
            os.unlink(str(plist))
        forget(("file_write", "launchd"))
        cli._out("cleanup schedule: off (%s)" % ("stopped and removed" if (loaded or cur is not None) else "it was not on"))
        return
    data = render_schedule_plist(label, paths.workspace_dir())
    same = cur == manifest.sha_bytes(data)
    have_file = any(s["action"] == "file_write" for s in mine())
    have_load = any(s["action"] == "launchd" for s in mine())
    if same and have_file and loaded and have_load:
        cli._out("cleanup schedule: already on (Thursday 03:00)")
        return
    if loaded and not same:
        rc, _, _ = call("launchctl", ["bootout", "%s/%s" % (dom, label)])
        if rc != 0:
            raise UsageError("launchctl bootout %s failed (exit %d): nothing changed" % (label, rc))
        loaded = False
    if not (same and have_file):
        forget(("file_write",))
        manifest.ensure_dirs(SCHEDULE_ROW, plist.parent)
        _precreate_log(state.ensure_dir(state.ensure_root() / "logs"))
        with manifest.recorded(SCHEDULE_ROW, "file_write", plist, before=None, before_sha256=None):
            state.atomic_write(plist, data, 0o644)
    else:
        _precreate_log(state.ensure_dir(state.ensure_root() / "logs"))
    if not loaded:
        forget(("launchd",))
        with manifest.recorded(SCHEDULE_ROW, "launchd", plist, before=False, before_sha256=None, label=label):
            rc, _, _ = call("launchctl", ["bootstrap", dom, str(plist)])
            if rc != 0:
                raise UsageError("launchctl bootstrap %s failed (exit %d): the plist is written but not loaded; run `shipm cleanup schedule off` to remove it" % (label, rc))
    elif not have_load:
        with manifest.recorded(SCHEDULE_ROW, "launchd", plist, before=False, before_sha256=None, label=label):
            pass
    tail = "" if _flag("cleanup.enabled") else "; cleanup.enabled is off, so it does nothing yet"
    cli._out("cleanup schedule: on (Thursday 03:00; a preview report unless cleanup.delete is on%s)" % tail)


def _catchup_now() -> float:
    seam = os.environ.get("SHIPMIRACLE_CLEANUP_NOW") if os.environ.get("SHIPMIRACLE_TEST") == "1" else None      # tests only: epoch seconds
    try:
        return float(seam) if seam else time.time()
    except ValueError:
        return time.time()


def catchup_due(now=None) -> bool:
    """True when the Thursday job may have been missed: cleanup.enabled is on, it is Thursday (local time) at or after 03:00, and runs.json has no run since this
    Thursday 03:00. bin/daily calls `shipm cleanup --catch-up`, which runs the scheduled semantics only then. A run that was only "skipped: busy" records nothing,
    so the next daily tries again."""
    if not _flag("cleanup.enabled"):
        return False
    now = _catchup_now() if now is None else now
    lt = time.localtime(now)
    if lt.tm_wday != 3:
        return False
    start = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 3, 0, 0, 0, 0, -1))
    if now < start:
        return False
    return not any(isinstance(r.get("ts"), (int, float)) and r["ts"] >= start for r in _read_runs())


def _nice() -> None:
    try:
        os.nice(10)
    except (OSError, AttributeError):
        pass


def last_report(short=False) -> str:
    if short:
        runs = _read_runs()
        return runs[-1].get("digest", "Cleanup: no run yet") if runs else "Cleanup: no run yet"
    try:
        return state.read_bytes_nofollow(cleanup_dir() / "last.md").decode("utf-8", "replace")
    except (OSError, ShipmiracleError):
        return "No cleanup report yet. Run `shipm cleanup` for a preview.\n"


def run_once(delete, write, host_check=None, now=None, classes=CLASS_ORDER, note=None):
    """One preview or deleting run; returns (report, plan). write=True saves last.md/runs.json. The caller decided whether delete is allowed.
    A deleting run first proves the state folder is writable (else it only previews); a failure to save the report never loses the report."""
    ctx = Context(now=now)
    plan = scan(ctx, classes)
    ex = None
    if delete:
        try:
            ensure_state_writable()
        except Exception as e:
            delete = False
            plan["not_checked"].append("the state folder is not writable (%s): nothing was deleted" % type(e).__name__)
            note = "preview only: the state folder is not writable"
        else:
            ex = {"bytes": 0, "count": 0, "failed": 0} if not ctx.inuse.ok else execute(ctx, plan)
    rep = build_report(ctx, plan, "deleted" if delete else "preview", ex, note)
    if write:
        try:
            write_outputs(ctx, rep)
        except Exception as e:
            rep["not_checked"].append("the report could not be saved (%s)" % type(e).__name__)
    return rep, plan


def run(a, host_check=None) -> int:
    from . import cli
    rargs = list(getattr(a, "rargs", None) or [])
    use_run, sched, last, short = bool(getattr(a, "run", False)), bool(getattr(a, "scheduled", False)), bool(getattr(a, "last", False)), bool(getattr(a, "short", False))
    as_json = bool(getattr(a, "json", False))
    catch = bool(getattr(a, "catch_up", False))
    if rargs:
        if rargs[0] != "schedule" or len(rargs) != 2 or rargs[1] not in ("on", "off") or use_run or sched or last or short or as_json or catch:
            raise UsageError("usage: shipm cleanup [--json] | --run | --scheduled | --last [--short] | schedule on|off")
        schedule(rargs[1] == "on")
        return 0
    if catch:                                   # hidden: bin/daily's Thursday catch-up; prints ONE line (the digest, never file names)
        if use_run or sched or last or short or as_json:
            raise UsageError("--catch-up stands alone")
        if not _flag("cleanup.enabled"):
            cli._out("cleanup: off")
            return 0
        if not catchup_due():
            cli._out("cleanup: nothing due today")
            return 0
        sched = True
    if short and not last:
        raise UsageError("--short goes with --last")
    if sum((use_run, sched, last)) > 1:
        raise UsageError("use only one of --run, --scheduled, --last")
    if last:
        cli._out(last_report(short).rstrip("\n"))
        return 0
    if sched:
        if not _flag("cleanup.enabled"):
            cli._out("cleanup is off (cleanup.enabled): nothing done")
            return 0
        busy = (host_check or host_busy)()
        if busy:
            cli._out("cleanup: skipped: busy")
            return 0
    if use_run:
        _owner_only("shipm cleanup --run")                 # deleting by hand is the owner's act, never a chat's; the preview, --scheduled and --catch-up (launchd / daily) are not affected
    if use_run and not _flag("cleanup.enabled"):
        raise UsageError("cleanup is off: turn it on with `shipm config set cleanup.enabled on` (the preview `shipm cleanup` always works)")
    delete = use_run or (sched and _flag("cleanup.delete"))
    note = "preview: cleanup.delete is off" if sched and not delete else None
    _nice()
    if sched and not catch:
        try:                                    # launchd made its log 0644 if it was not pre-created: tighten it (a regular file of ours only, never a link)
            st = os.fstat(1)
            if stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid():
                os.fchmod(1, 0o600)
        except OSError:
            pass
    if not (use_run or sched):
        rep, _ = run_once(False, False)
    else:
        try:
            with state.locked("cleanup", timeout=1.0):
                rep, _ = run_once(delete, True, note=note)
        except LockTimeout:
            cli._out("cleanup: another cleanup is running")
            return 0 if sched else 1
    if catch:
        cli._out(rep["digest"])
    elif as_json:
        cli._json({"cleanup": rep})
    else:
        cli._out(render_md(rep).rstrip("\n"))
    return 0
