"""Mock containment actions. They change nothing outside this process: they validate the target and append to
an audit log. They refuse to run at all when constructed in bench mode."""
from __future__ import annotations

import datetime as dt
import ipaddress
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

ACTIONS = ("revoke_session", "block_ip", "disable_user")
_ACCOUNT = re.compile(r"^[\w.\-]+(@[\w.\-]+\.\w+)?$|^S-1-\d+(-\d+)+$", re.I)


class ContainmentDisabled(RuntimeError):
    pass


def validate_target(action: str, target: str) -> str | None:
    """Returns an error message, or None when the target is well-formed for the action."""
    if action not in ACTIONS:
        return f"unknown action {action!r}"
    if action == "block_ip":
        try:
            ip = ipaddress.ip_address(target)
        except ValueError:
            return f"not an IP address: {target!r}"
        if ip.is_private or ip.is_loopback or ip.is_unspecified or ip.is_reserved:
            return f"refusing to block non-public address {target}"
        return None
    if not _ACCOUNT.match(target or ""):
        return f"not an account (UPN, name or SID): {target!r}"
    return None


@dataclass
class MockActions:
    bench_mode: bool = True
    audit_log: Path | None = None
    executed: list[dict] = field(default_factory=list)

    def run(self, action: str, target: str, *, approved_by: str, reason: str = "") -> dict:
        if self.bench_mode:
            raise ContainmentDisabled("containment is disabled in bench mode")
        err = validate_target(action, target)
        if err:
            return {"ok": False, "action": action, "target": target, "error": err}
        rec = {"ok": True, "mock": True, "action": action, "target": target, "approved_by": approved_by,
               "reason": reason, "ts": dt.datetime.now().isoformat(timespec="seconds"),
               "effect": {"revoke_session": f"(mock) all refresh tokens for {target} revoked",
                          "block_ip": f"(mock) {target} added to the perimeter block list",
                          "disable_user": f"(mock) account {target} disabled"}[action]}
        self.executed.append(rec)
        if self.audit_log:
            self.audit_log.parent.mkdir(parents=True, exist_ok=True)
            with self.audit_log.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")
        return rec
