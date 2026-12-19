"""The one project resolver.

A CANDIDATE is a direct child of the Developer folder whose name does not start with "." and that is a real repo: `<child>/.git` is a folder
with a HEAD file, or a file with a valid `gitdir:` pointer; a `.git` file that points into `<other child>/.git/worktrees/...` is a worktree of that
project (part of it, never a project of its own). A LISTED project (list_projects, names, `shipm projects`, the panel cards, reports, digest, ideas,
watch, ci-status, sync-tools) is a candidate that has a registry entry whose role is `project` (a missing role reads as project). Folders that are not
registered or are `helper` are not listed (see unlisted()). Safety net: no registry file yet (fresh install) or an unreadable one -> every candidate is
listed, and a damaged file is said once. resolve() and get() keep the wide old scan (any `.git`) so the gate and the hooks still see helper folders.
resolve() never guesses: a path that is not provably inside one project is None. No subprocess runs in list_projects/names/get/resolve;
only scope() with STATUS checks runs `git ls-files` (seam: `_run_git`). data.js listProjectNames is the same rule in JS."""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from . import ShipmiracleError, UsageError
from . import config, paths

SCOPES = ("all", "template", "standards", "ci")
_MAX_WALK = 40
_GITDIR_RE = re.compile(r"gitdir:\s*(.+)/\.git/worktrees/[^/]+/?")
_STACK_RE = re.compile(r"Stack rules — (iOS|Notes)")
_GIT_TIMEOUT = 10.0
# every git call of the package: no fsmonitor, no hooks, and an environment that cannot redirect git elsewhere
GIT_PREFIX = ["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null"]
_GIT_ENV_KEEP = ("PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR")


def git_env() -> dict:
    """A clean environment for git: only PATH, HOME, LANG, LC_*, TMPDIR (so GIT_DIR, GIT_WORK_TREE, GIT_INDEX_FILE, GIT_CONFIG*,
    GIT_CEILING_DIRECTORIES, GIT_EXEC_PATH and friends from the caller never change what git reads)."""
    return {k: os.environ[k] for k in _GIT_ENV_KEEP if k in os.environ}


def unsafe_name(n: str) -> bool:
    """A folder name with a control character (category C*: newline, NUL, escape, bidi marks...) could add lines to the
    line-oriented shell consumers; such folders are never listed."""
    return any(unicodedata.category(c).startswith("C") for c in n)


@dataclass(frozen=True)
class Project:
    id: str
    name: str
    path: str       # dev/<name> as listed (not resolved)
    real: str       # realpath of path
    symlink: bool
    git: str        # "dir" or "file"
    hub: bool
    held: bool


def _dev(dev) -> str:
    return str(dev if dev is not None else paths.dev_dir())


def _ws(ws) -> Path:
    return Path(ws) if ws is not None else paths.workspace_dir()


def project_id(path) -> str:
    """12 hex chars of sha256("shipmiracle-project:" + realpath(path)); the same for a path and its realpath."""
    real = os.path.realpath(os.path.expanduser(str(path)))
    return hashlib.sha256(("shipmiracle-project:" + real).encode("utf-8", "surrogateescape")).hexdigest()[:12]


def _listed(dev: str) -> List[str]:
    """The WIDE scan (resolve, get): direct children of dev, not dot-named, with `.git` existing; sorted by codepoint."""
    try:
        entries = os.listdir(dev)
    except OSError:
        return []
    return sorted(n for n in entries if not n.startswith(".") and not unsafe_name(n) and os.path.exists(os.path.join(dev, n, ".git")))


def inspect_repo(dev: str, name: str) -> tuple:
    """What `<dev>/<name>/.git` is: ("repo", "") a real repo (a .git folder with a HEAD file, or a .git file with a valid gitdir pointer);
    ("worktree", PARENT) a linked worktree of the direct child PARENT of dev (its own project is PARENT); ("junk", why) anything else
    (empty .git folder, a .git file that is not a pointer, a pointer to nowhere, no .git). Reads two tiny things; no subprocess."""
    base = os.path.join(dev, name)
    g = os.path.join(base, ".git")
    if os.path.isdir(g):
        return ("repo", "") if os.path.isfile(os.path.join(g, "HEAD")) else ("junk", "the .git folder has no HEAD")
    if not os.path.isfile(g):
        return ("junk", "no .git")
    try:
        with open(g, "rb") as f:
            first = f.read(4096).decode("utf-8", "replace").splitlines()[:1]
    except OSError:
        return ("junk", "the .git file cannot be read")
    m = re.fullmatch(r"gitdir:\s*(.+?)\s*", first[0]) if first else None
    if not m or "\x00" in m.group(1):
        return ("junk", "the .git file is not a gitdir pointer")
    target = m.group(1)
    if not os.path.isabs(target):
        target = os.path.join(base, target)
    target = os.path.realpath(target)
    if not os.path.isfile(os.path.join(target, "HEAD")):
        return ("junk", "the gitdir pointer leads nowhere")
    wm = re.fullmatch(r"(.+)/\.git/worktrees/[^/]+", target)
    if wm:
        main = wm.group(1)
        if os.path.dirname(main) == os.path.realpath(dev) and os.path.realpath(base) != main:
            return ("worktree", os.path.basename(main))
    return ("repo", "")


def _listed_real(dev: str) -> List[str]:
    """The HARDENED scan: as _listed, but only real repos that are not worktrees of another child."""
    return [n for n in _listed(dev) if inspect_repo(dev, n)[0] == "repo"]


def skipped_names(dev=None) -> List[str]:
    """Folders that would be projects but have a control character in the name (listed with the escapes visible, for warnings)."""
    d = _dev(dev)
    try:
        entries = os.listdir(d)
    except OSError:
        return []
    return sorted(n.encode("unicode_escape", "backslashreplace").decode("ascii") for n in entries
                  if not n.startswith(".") and unsafe_name(n) and os.path.exists(os.path.join(d, n, ".git")))


def held_names(ws=None) -> List[str]:
    """config/ci-hold.txt: lines trimmed, blank lines and lines starting with '#' (after trimming) ignored."""
    try:
        text = (_ws(ws) / "config" / "ci-hold.txt").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    out = []
    for line in text.split("\n"):
        s = line.strip()
        if s and not s.startswith("#"):
            out.append(s)
    return out


def _looks_like_engine(d: str) -> bool:
    return os.path.isfile(os.path.join(d, "shipmiracle", "__init__.py")) and os.path.isfile(os.path.join(d, "bin", "shipm"))


def engine_keys(dev=None, ws=None) -> set:
    """Fold-keys (paths.fold of the realpath) of the folders that are the Shipmiracle engine itself: this workspace (the folder the package runs from), config
    engine.dir, and <projects folder>/shipmiracle when it looks like the engine (shipmiracle/__init__.py and bin/shipm). data.js engineDirs() is the same rule."""
    cands = [str(_ws(ws))]
    try:
        ed = config.get("engine.dir")
        if ed:
            cands.append(str(ed))
    except ShipmiracleError:
        pass            # a damaged config: the other two sources still apply
    clone = os.path.join(_dev(dev), "shipmiracle")
    if _looks_like_engine(clone):
        cands.append(clone)
    return {paths.fold(os.path.realpath(c)) for c in cands}


def show_engine() -> bool:
    """config projects.show_engine (default off). A damaged config reads as off: the engine stays hidden."""
    try:
        return bool(config.get("projects.show_engine"))
    except ShipmiracleError:
        return False


def _visible(projs: List[Project], dev, ws, include_engine: bool) -> List[Project]:
    """Drop the engine checkout (and any alias of it) from a scan unless include_engine or projects.show_engine. Only the LIST changes: resolve(), get()
    and the registry still see the folder (the gate, hooks and protection need it)."""
    if include_engine or show_engine():
        return projs
    keys = engine_keys(dev, ws)
    return [p for p in projs if paths.fold(p.real) not in keys]


def _git_kind(gitpath: str) -> str:
    return "dir" if os.path.isdir(gitpath) else "file"


def _prefix_hit(keys, fp):
    """Longest key that equals fp or is a path-prefix of it; keys is [(key, Project)]. None when no key matches."""
    best = None
    for key, proj in keys:
        if fp == key or fp.startswith(key.rstrip("/") + "/"):
            if best is None or len(key) > len(best[0]):
                best = (key, proj)
    return best[1] if best else None


def _hub_name(base: List[Project], ws) -> Optional[str]:
    """Name of the project that is the main checkout of the workspace, or None when the workspace is not a project."""
    try:
        mc = paths.main_checkout(_ws(ws))
        hit = _match(base, os.path.realpath(str(mc)))
    except (OSError, ValueError):
        return None
    return hit.name if hit is not None else None


def _scan(d: str, real: bool = True):
    """(projects without hub/held flags, [(alias name, kept name)]). Two names for the same folder (same real path, compared with paths.fold:
    case-insensitive where the file system is): the real folder is kept and the symlink alias dropped; two symlinks: the first by name is kept.
    real=True: the hardened scan (real repos, no worktree folders); real=False: the wide old scan (resolve, get)."""
    kept = {}
    dropped = []
    for n in (_listed_real(d) if real else _listed(d)):
        p = os.path.join(d, n)
        pr = Project(project_id(p), n, p, os.path.realpath(p), os.path.islink(p), _git_kind(os.path.join(p, ".git")), False, False)
        key = paths.fold(pr.real)
        old = kept.get(key)
        if old is None:
            kept[key] = pr
        elif old.symlink and not pr.symlink:
            dropped.append((old.name, pr.name)); kept[key] = pr
        else:
            dropped.append((pr.name, old.name))
    return sorted(kept.values(), key=lambda x: x.name), sorted(dropped)


def collisions(dev=None) -> List[tuple]:
    """[(alias folder, folder kept)] for names that point at the same folder as another listed name; those aliases are not projects."""
    return _scan(_dev(dev))[1]


def _roles():
    """('registry', {id: role}) | ('fresh', {}) no registry file yet | ('corrupt', {}) the file cannot be read. Read-only; the registry module is imported
    here (it imports this one). A corrupt file is said once per process on stderr."""
    from . import registry
    try:
        if not os.path.lexists(str(registry.path())):
            return "fresh", {}
        reg = registry.load()
    except (ShipmiracleError, OSError, ValueError) as e:
        _warn_corrupt(e)
        return "corrupt", {}
    return "registry", {i: registry.role_of(e) for i, e in reg["projects"].items()}


_WARNED = []


def _warn_corrupt(e) -> None:
    if not _WARNED:
        _WARNED.append(1)
        sys.stderr.write("shipm: warning: the project registry cannot be read (%s); every repo folder is listed until it is fixed (shipm doctor)\n" % type(e).__name__)


def listing_mode() -> str:
    """'registry' (the listing rule is on), 'fresh' (no registry file: the folder scan) or 'corrupt' (unreadable file: the folder scan)."""
    return _roles()[0]


def _registry_filter(base: List[Project], d: str, ws) -> List[Project]:
    """The listing rule: keep candidates whose registry role is `project`. The engine checkout (what _visible decides about) passes unless it is a
    helper, registered or not. A fresh or corrupt registry keeps everything."""
    mode, roles = _roles()
    if mode != "registry":
        return base
    keys = engine_keys(d, ws)
    return [p for p in base if roles.get(p.id) == "project" or (paths.fold(p.real) in keys and roles.get(p.id) in (None, "workspace"))]


def _with_flags(base: List[Project], shown: List[Project], ws) -> List[Project]:
    hub = _hub_name(base, ws)
    held = set(held_names(ws))
    return [Project(p.id, p.name, p.path, p.real, p.symlink, p.git, p.name == hub, p.name in held) for p in shown]


def candidates(dev=None, ws=None, strict: bool = False, include_engine: bool = True) -> List[Project]:
    """Every real repo folder (hardened scan) WITHOUT the registry rule: what may be proposed for registration. Worktree folders and junk are not here."""
    d = _dev(dev)
    base, dropped = _scan(d, True)
    if dropped and strict:
        raise ShipmiracleError("projects %s and %s are the same folder (id collision)" % dropped[0])
    return _with_flags(base, _visible(base, d, ws, include_engine), ws)


def list_projects(dev=None, ws=None, strict: bool = False, include_engine: bool = False, wide: bool = False) -> List[Project]:
    """The listed projects, sorted by name: real repos with a registry entry whose role is `project` (see the module text for the fresh/corrupt
    fallback). An alias (second name for one folder) is dropped and reported by collisions(); with strict=True it raises ShipmiracleError instead.
    The engine checkout is not a project and is left out unless include_engine=True or config projects.show_engine is on. wide=True is the old scan
    (any `.git`, no registry rule): only resolve() and get() use it."""
    d = _dev(dev)
    base, dropped = _scan(d, not wide)
    if dropped and strict:
        raise ShipmiracleError("projects %s and %s are the same folder (id collision)" % dropped[0])
    shown = _visible(base, d, ws, include_engine)
    if not wide:
        shown = _registry_filter(shown, d, ws)
    return _with_flags(base, shown, ws)


def names(dev=None, include_engine: bool = False) -> List[str]:
    """Project names only (the exact list the panel, bin/idea and bin/shipm-watch show), sorted. A second name for a folder that is already listed
    (a symlink alias, a bind mount or a case variant on a case-insensitive disk) is not listed: it is the same project (see collisions())."""
    d = _dev(dev)
    return [p.name for p in _registry_filter(_visible(_scan(d)[0], d, None, include_engine), d, None)]


def unlisted(dev=None, ws=None) -> List[dict]:
    """The folders under the projects folder that are NOT listed, each {"name", "reason", "detail"}: reason is `helper`, `worktree` (detail = the project it
    belongs to), `not-registered`, `not-a-repo` (detail = why) or `duplicate` (an alias of a listed folder). Dot-named and control-character folders
    and folders without any `.git` are not mentioned. Empty when the listing rule is off (fresh or corrupt registry: everything is listed)."""
    d = _dev(dev)
    mode, roles = _roles()
    out = []
    listed = {p.name for p in list_projects(d, ws, include_engine=True)}
    eng = engine_keys(d, ws)
    for n in _listed(d):
        if n in listed:
            continue
        kind, why = inspect_repo(d, n)
        if kind == "worktree":
            out.append({"name": n, "reason": "worktree", "detail": why})
        elif kind == "junk":
            out.append({"name": n, "reason": "not-a-repo", "detail": why})
        elif mode != "registry":
            continue
        elif paths.fold(os.path.realpath(os.path.join(d, n))) in eng:
            continue            # the engine checkout is hidden by its own switch (projects.show_engine), not by the registry
        else:
            r = roles.get(project_id(os.path.join(d, n)))
            if r == "helper":
                out.append({"name": n, "reason": "helper", "detail": ""})
            elif r is None:
                out.append({"name": n, "reason": "not-registered", "detail": ""})
            elif r != "project":
                out.append({"name": n, "reason": r, "detail": ""})
            else:
                out.append({"name": n, "reason": "duplicate", "detail": ""})
    return sorted(out, key=lambda x: x["name"])


def lookalikes(dev=None) -> List[tuple]:
    """[(name a, name b)] for two DIFFERENT folders whose names differ only in case, '-' vs '_' or spaces (ALJUF-Deploy / aljuf_deploy). Both are real
    projects (nothing is hidden or merged); the pair is reported so the owner can see two cards may be one project cloned twice."""
    seen = {}
    out = []
    d = _dev(dev)
    for p in _visible(_scan(d)[0], d, None, False):
        k = re.sub(r"[-_ ]+", "-", unicodedata.normalize("NFC", p.name).casefold())
        if k in seen:
            out.append((seen[k], p.name))
        else:
            seen[k] = p.name
    return sorted(out)


def get(name, dev=None) -> Optional[Project]:
    """The project with exactly this listed name, else None. '', '.', '..', dot-names and anything with a slash or NUL are None."""
    if not isinstance(name, str) or not name or name.startswith(".") or "/" in name or unsafe_name(name):
        return None
    for p in list_projects(dev, include_engine=True, wide=True):
        if p.name == name:
            return p
    return None


def _keys(projs: List[Project]):
    out = []
    for p in projs:
        out.append((paths.fold(p.real), p))
        out.append((paths.fold(p.path), p))
    return out


def _match(projs: List[Project], real_path: str) -> Optional[Project]:
    return _prefix_hit(_keys(projs), paths.fold(real_path))


def _worktree_segment(projs: List[Project], dev: str, p: str) -> Optional[Project]:
    root = paths.fold(os.path.realpath(dev)).rstrip("/") + "/.worktrees/"
    fp = paths.fold(p)
    if not fp.startswith(root):
        return None
    seg = fp[len(root):].split("/", 1)[0]
    if not seg:
        return None
    exact = [pr for pr in projs if paths.fold(pr.name) == seg]
    if len(exact) == 1:
        return exact[0]
    return None     # no project of that name, or case-variants that cannot be told apart: do not guess


def _gitfile_worktree(projs: List[Project], p: str) -> Optional[Project]:
    cur = p if os.path.isdir(p) else os.path.dirname(p)
    for _ in range(_MAX_WALK):
        g = os.path.join(cur, ".git")
        if os.path.lexists(g):
            if os.path.isdir(g):
                return None
            try:
                with open(g, "rb") as f:
                    first = f.read(4096).decode("utf-8", "replace").splitlines()[:1]
            except OSError:
                return None
            if not first:
                return None
            m = _GITDIR_RE.fullmatch(first[0].strip())
            if not m:
                return None
            x = m.group(1)
            if not os.path.isabs(x):
                x = os.path.join(cur, x)
            return _match(projs, os.path.realpath(x))
        parent = os.path.dirname(cur)
        if parent == cur:
            return None
        cur = parent
    return None


def resolve(path, dev=None) -> Optional[Project]:
    """The project that owns `path`, or None. Absolute paths only (relative, empty, NUL: None). First match wins:
    (1) realpath; (2) dev/.worktrees/<project>/...; (3) longest prefix of a project's real or listed path;
    (4) nearest .git file of a git worktree whose gitdir points into a project. Anything else: None."""
    if isinstance(path, os.PathLike):
        path = os.fspath(path)
    if not isinstance(path, str) or not path or "\x00" in path:
        return None
    path = os.path.expanduser(path)
    if not os.path.isabs(path):
        return None
    d = _dev(dev)
    projs = list_projects(d, include_engine=True, wide=True)
    if not projs:
        return None
    p = os.path.realpath(path)
    return _worktree_segment(projs, d, p) or _match(projs, p) or _gitfile_worktree(projs, p)


# ---- scopes (the conditions of the three loops in sync-tools) ----

def _run_git(argv, cwd):
    """Seam for tests. Returns (returncode, stdout text); timeout or missing git counts as a failure (1, "")."""
    try:
        r = subprocess.run(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           timeout=_GIT_TIMEOUT, shell=False, env=git_env())
    except (OSError, subprocess.SubprocessError):
        return 1, ""
    return r.returncode, r.stdout.decode("utf-8", "replace")


def status_tracked(p: Project) -> bool:
    """`git ls-files | grep -qix docs/STATUS.md`: some tracked path equals docs/STATUS.md ignoring case."""
    rc, out = _run_git(GIT_PREFIX + ["ls-files"], p.path)
    return rc == 0 and any(line.lower() == "docs/status.md" for line in out.split("\n"))


_STD_MARKER = "SHIPMIRACLE-STANDARD BEGIN"      # the managed block in CLAUDE.md (shipmiracle.standard); the old standard is the AGENTS.md block


def _read_small(path: str) -> Optional[str]:
    try:
        with open(path, "rb") as f:
            return f.read(2 * 1024 * 1024).decode("utf-8", "replace")
    except OSError:
        return None


def _agents_file(p: Project) -> bool:
    """A template-based project: CLAUDE.md with the managed standard block (new), else the old AGENTS.md (kept for one release)."""
    if os.path.isfile(os.path.join(p.path, "AGENTS.md")):
        return True
    c = os.path.join(p.path, "CLAUDE.md")
    if os.path.isfile(c):
        text = _read_small(c)
        return text is not None and _STD_MARKER in text
    return False


def _in_scope(p: Project, kind: str) -> bool:
    if kind == "template":     # loop 1: dir, not symlink, not the workspace, AGENTS.md + .claude/, not held
        return (not p.symlink and not p.hub and _agents_file(p) and os.path.isdir(os.path.join(p.path, ".claude"))
                and not p.held)
    if kind == "standards":    # loop 2: */AGENTS.md, not symlink, not held, STATUS tracked; NOT the hub (Phase 3a: the workspace's
        # docs/standards is the SOURCE of the standard, never a sync target; the old loop did refresh the hub's AGENTS.md)
        return not p.symlink and not p.hub and _agents_file(p) and not p.held and status_tracked(p)
    if kind == "ci":           # loop 3: .git dir, not symlink, AGENTS.md, not the workspace, not held, STATUS tracked, not iOS/Notes
        if p.symlink or p.git != "dir" or p.hub or not _agents_file(p) or p.held or not status_tracked(p):
            return False
        # Stack rules sit in CLAUDE.md (migrated) or AGENTS.md (old, kept for one release): either file excludes iOS/Notes
        texts = [_read_small(os.path.join(p.path, n)) for n in ("CLAUDE.md", "AGENTS.md") if os.path.isfile(os.path.join(p.path, n))]
        texts = [x for x in texts if x is not None]
        if not texts:
            return True     # `grep -qE` failing on an unreadable file does not skip the project in the old loop
        return not any(_STACK_RE.search(x) for x in texts)
    raise UsageError("unknown scope")


def scope(projects, kind: str) -> List[Project]:
    """Filter `projects` (as returned by list_projects) for a consumer: all | template | standards | ci. Order is kept."""
    if kind not in SCOPES:
        raise UsageError("unknown scope")
    return [p for p in projects if kind == "all" or _in_scope(p, kind)]
