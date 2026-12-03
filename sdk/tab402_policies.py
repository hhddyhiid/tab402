"""Policy templates for Tab402 sessions.

A template is a JSON document a person can read, review and diff, plus a function that turns it
into the exact tuple `SpendTab.openSession` takes. The point is not to hide the policy but to make
the safe policy the default: the numbers below are deliberately small, and a child template is
checked against its parent before anything is signed.

Usage from Python:

    from sdk.tab402_policies import load, open_session_args
    doc = load("research-agent")
    key, parent, policy, allow = open_session_args(doc, agent_address)

`policy` is the tuple in ABI order: (perChargeCap, windowCap, totalCap, epochLength, expiresAt,
allowDelegate, label).
"""

from __future__ import annotations

import json
import time
from pathlib import Path

TEMPLATES = Path(__file__).resolve().parent.parent / "policies"
SCALE = 10 ** 6  # tUSD8 has 6 decimals

REQUIRED = ("name", "description", "perChargeCap", "windowCap", "totalCap", "epochLength", "expiresInHours", "allowDelegate")


class PolicyError(ValueError):
    """A template that would deploy a policy the contract would reject, or a weaker one than it says."""


def names() -> list[str]:
    return sorted(p.stem for p in TEMPLATES.glob("*.json") if not p.name.startswith("_"))


def load(name: str) -> dict:
    path = TEMPLATES / f"{name}.json"
    if not path.is_file():
        raise PolicyError(f"no template called {name!r}; available: {', '.join(names())}")
    doc = json.loads(path.read_text())
    validate(doc)
    return doc


def _units(value) -> int:
    """A tUSD8 amount from a decimal string or number, without float arithmetic."""
    if isinstance(value, int):
        return value
    text = str(value).strip()
    whole, _, frac = text.partition(".")
    if not whole.isdigit() or (frac and not frac.isdigit()) or len(frac) > 6:
        raise PolicyError(f"{value!r} is not a tUSD8 amount with at most 6 decimals")
    return int(whole) * SCALE + int((frac + "000000")[:6])


def validate(doc: dict) -> None:
    missing = [k for k in REQUIRED if k not in doc]
    if missing:
        raise PolicyError(f"template is missing {', '.join(missing)}")
    per, win, total = (_units(doc[k]) for k in ("perChargeCap", "windowCap", "totalCap"))
    if per <= 0 or win <= 0 or total <= 0:
        raise PolicyError("caps must be positive: a zero cap is a session that can never pay")
    if not (per <= win <= total):
        raise PolicyError("caps must satisfy per-charge <= window <= lifetime; otherwise a charge the "
                          "per-charge cap allows could never fit the window")
    if int(doc["epochLength"]) <= 0:
        raise PolicyError("epochLength must be positive (a window of zero seconds never resets)")
    if float(doc["expiresInHours"]) <= 0:
        raise PolicyError("expiresInHours must be positive")
    label = doc.get("label", "")
    if len(label.encode()) > 32:
        raise PolicyError("label must fit in bytes32")


def policy_tuple(doc: dict, now: int | None = None) -> tuple:
    """The `Policy` struct in ABI order, with `expiresInHours` resolved against `now`."""
    now = int(now if now is not None else time.time())
    validate(doc)
    label = doc.get("label", "")
    label_word = int.from_bytes(label.encode()[:32].ljust(32, b"\x00"), "big")
    return (
        _units(doc["perChargeCap"]),
        _units(doc["windowCap"]),
        _units(doc["totalCap"]),
        int(doc["epochLength"]),
        now + int(float(doc["expiresInHours"]) * 3600),
        bool(doc["allowDelegate"]),
        label_word,
    )


def open_session_args(doc: dict, key: str, parent: int = 0, now: int | None = None) -> tuple:
    allow = doc.get("allowPayees") or []
    return key, int(parent), policy_tuple(doc, now), list(allow)


def fits_under(child: dict, parent: dict, now: int | None = None) -> bool:
    """Would `SpendTab.openSession` accept this child under that parent?

    The contract checks exactly these four inequalities; checking them here means a CLI or a UI
    can refuse to build a transaction that would revert, and say which number is too big.
    """
    if int(child.get("parent", 0) or 0) == 0:
        return True
    cp, pp = policy_tuple(child, now), policy_tuple(parent, now)
    return cp[0] <= pp[0] and cp[1] <= pp[1] and cp[2] <= pp[2] and cp[4] <= pp[4]


def why_not_under(child: dict, parent: dict, now: int | None = None) -> list[str]:
    """The specific numbers that make a child invalid under its parent (empty when it fits)."""
    cp, pp = policy_tuple(child, now), policy_tuple(parent, now)
    out = []
    for i, name in ((0, "perChargeCap"), (1, "windowCap"), (2, "totalCap")):
        if cp[i] > pp[i]:
            out.append(f"{name}: child {cp[i] / SCALE:.6f} > parent {pp[i] / SCALE:.6f}")
    if cp[4] > pp[4]:
        out.append("expiresAt: the child would outlive its parent")
    return out


def describe(doc: dict) -> str:
    per, win, total = (_units(doc[k]) / SCALE for k in ("perChargeCap", "windowCap", "totalCap"))
    hours = float(doc["expiresInHours"])
    window = int(doc["epochLength"])
    unit = "hour" if window == 3600 else ("day" if window == 86400 else f"{window}s")
    return (
        f"{doc['name']}: {per:.6f} tUSD8 per charge, {win:.6f} per {unit}, "
        f"{total:.6f} lifetime, expires in {hours:g} h, "
        f"{'can delegate' if doc['allowDelegate'] else 'cannot delegate'} — {doc['description']}"
    )
