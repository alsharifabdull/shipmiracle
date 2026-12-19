"""Read-only view of the guards-off marker <state>/v1/guards-off.json ({"v":1,"since":..,"by":..,"halves":["claude","git"]}).

ops/guards-off/guards-off writes it (`off`) and removes it (`on`); this module only READS it, so `shipm init`, `shipm uninstall` and `shipm doctor --rows` can treat
"guards off on purpose (owner choice)" as a valid state instead of a problem. It writes nothing, needs no owner and does not depend on any other guard code.
A missing, unreadable, linked or malformed marker counts as 'guards on' (fail closed: the checks then report what they always reported)."""
from __future__ import annotations

import json
import os
import stat

from . import paths

HALVES = ("claude", "git")


def marker_path() -> str:
    return str(paths.state_dir() / "v1" / "guards-off.json")


def read():
    """The marker dict, or None when the file is absent or not a valid v1 marker."""
    p = marker_path()
    try:
        st = os.lstat(p)
        if not stat.S_ISREG(st.st_mode) or st.st_size > 4096:
            return None
        with open(p, "r", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict) or d.get("v") != 1 or not isinstance(d.get("halves"), list) or not all(h in HALVES for h in d["halves"]):
        return None
    if not isinstance(d.get("since"), str):
        d["since"] = ""
    return d


def active(half=None) -> bool:
    """True while the marker exists (and, with `half`, lists that half)."""
    d = read()
    return d is not None and (half is None or half in d["halves"])


def since() -> str:
    """The date part of the marker's `since` (YYYY-MM-DD), '' when unknown."""
    d = read()
    return (d or {}).get("since", "")[:10]


def phrase() -> str:
    """The one sentence the checks show: 'off on purpose (guards off, owner choice since 2026-12-19)'."""
    s = since()
    return "off on purpose (guards off, owner choice%s)" % (" since " + s if s else "")
