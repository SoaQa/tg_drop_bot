"""Outgoing snapshots only; commands and authoritative state remain unchanged."""

from __future__ import annotations

import copy
import json

STATE_PROTOCOL = "delta-v1"


def compact_json(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class StateFrames:
    """A per-connection baseline, reset by every start/resume and terminal result."""

    def __init__(self, *, delta: bool) -> None:
        self.delta = delta
        self.previous: dict | None = None
        self.revision = 0

    def encode(self, action: str, state: dict) -> str:
        self.revision += 1
        full: dict = {"type": "state", "action": action, "state": state}
        if not self.delta:
            return compact_json(full)
        full["revision"] = self.revision
        message = compact_json(full)
        if (
            self.previous is not None
            and action not in ("start", "resume")
            and state.get("status") == "playing"
        ):
            patch = {
                key: value
                for key, value in state.items()
                if key not in self.previous or value != self.previous[key]
            }
            removed = list(self.previous.keys() - state.keys())
            delta = compact_json(
                {
                    "type": "state",
                    "action": action,
                    "revision": self.revision,
                    "base": self.revision - 1,
                    "patch": patch,
                    "removed": removed,
                }
            )
            if len(delta.encode()) < len(message.encode()):
                message = delta
        # Public snapshots can contain nested lists shared with the physics state.
        self.previous = copy.deepcopy(state)
        return message
