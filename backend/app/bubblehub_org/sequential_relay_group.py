# ========= Copyright 2025-2026 @ Eigent.ai All Rights Reserved. =========
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
# ========= Copyright 2025-2026 @ Eigent.ai All Rights Reserved. =========
"""Sequential Relay Group Collaboration, Executable Group Actions & Lazy-Consent Handshake.

Brings BubbleHub's anti-spam multi-agent collaboration protocol into Eigent:
1. Sequential relay turns (each agent sees prior agents' fresh turns, skipping with `[PASS]`
   when no net-new constraints exist — eliminating blind parallel repetition).
2. Executable ```group-action``` blocks (`invite_bot`, `remove_bot`, `handoff`) executed live
   by the runtime with bounded hop count (`max_hops=4`).
3. Contract handshake: freezes `(rev, contract_hash)`, collects lightweight `ACK`/`NACK`
   signatures, and upon unanimous `ACK` starts a configurable lazy-consent auto-dispatch
   countdown (default 120s) that cancels immediately on any human message or explicit deny.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

_ACTION_BLOCK_RE = re.compile(r"```(?:group-action|group_action)\s*\n?(.*?)\n?```", re.S | re.I)


@dataclass(frozen=True)
class GroupAction:
    action: str  # invite_bot | remove_bot | handoff
    agent_id: str
    ask: str = ""
    reason: str = ""


def extract_group_actions(raw_text: str) -> tuple[str, list[GroupAction]]:
    """Strip ```group-action``` fenced JSON blocks and return (visible_text, actions)."""
    actions: list[GroupAction] = []

    def _consume(match: re.Match[str]) -> str:
        body = (match.group(1) or "").strip()
        if not body:
            return ""
        try:
            parsed = json.loads(body)
        except Exception:
            return ""
        items = parsed if isinstance(parsed, list) else ([parsed] if isinstance(parsed, dict) else [])
        for it in items:
            if not isinstance(it, dict):
                continue
            act = str(it.get("action") or "").strip().lower()
            aid = str(it.get("bot_id") or it.get("agent_id") or "").strip()
            if not aid:
                continue
            if act in ("invite_bot", "invite", "add_bot"):
                actions.append(GroupAction("invite_bot", aid, str(it.get("ask") or "")[:320], str(it.get("reason") or "")[:160]))
            elif act in ("remove_bot", "remove"):
                actions.append(GroupAction("remove_bot", aid, reason=str(it.get("reason") or "")[:160]))
            elif act in ("handoff", "relay", "ask_bot"):
                actions.append(GroupAction("handoff", aid, str(it.get("ask") or "")[:320]))
        return ""

    visible = _ACTION_BLOCK_RE.sub(_consume, str(raw_text or "")).strip()
    visible = re.sub(r"\n{3,}", "\n\n", visible).strip()
    return visible, actions


@dataclass
class ContractHandshake:
    contract_summary: str
    members: list[str]
    rev: int = 1
    auto_dispatch_delay_sec: float = 120.0
    signatures: dict[str, str] = field(default_factory=dict)  # agent_id -> ACK | NACK:<reason>
    state: str = "draft"  # draft | signing | countdown | dispatched | needs_you | cancelled
    countdown_due_at: float | None = None

    @property
    def contract_hash(self) -> str:
        raw = json.dumps({"rev": self.rev, "summary": self.contract_summary, "members": sorted(self.members)}, sort_keys=True)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    def sign(self, agent_id: str, verdict: str, *, reason: str = "", now: float | None = None) -> str:
        ts = time.time() if now is None else float(now)
        v = verdict.strip().upper()
        if v not in ("ACK", "NACK"):
            raise ValueError("verdict must be ACK or NACK")
        self.signatures[agent_id] = "ACK" if v == "ACK" else f"NACK:{reason}"
        if any(val.startswith("NACK") for val in self.signatures.values()):
            self.state = "needs_you"
            self.countdown_due_at = None
        elif all(self.signatures.get(m) == "ACK" for m in self.members):
            self.state = "countdown"
            self.countdown_due_at = ts + self.auto_dispatch_delay_sec
        else:
            self.state = "signing"
        return self.state

    def cancel(self, *, reason: str = "human_intervened") -> None:
        if self.state in ("signing", "countdown"):
            self.state = "cancelled"
            self.countdown_due_at = None

    def poll_auto_dispatch(self, *, now: float | None = None) -> bool:
        ts = time.time() if now is None else float(now)
        if self.state == "countdown" and self.countdown_due_at is not None and ts >= self.countdown_due_at:
            self.state = "dispatched"
            return True
        return False


class SequentialRelayGroup:
    """Runs ordered multi-agent relay dialogue with live group-action execution."""

    def __init__(self, members: list[str], *, max_hops: int = 4) -> None:
        self.members: list[str] = list(dict.fromkeys(members))
        self.max_hops = max(1, int(max_hops))
        self.messages: list[dict[str, Any]] = []
        self.active_handshake: ContractHandshake | None = None

    def run_human_turn(
        self,
        human_message: str,
        *,
        speaker_fn: Callable[[str, list[dict[str, Any]], str], str],
        initial_speakers: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Process a human message sequentially; cancels any pending lazy-consent countdown immediately."""
        if self.active_handshake and self.active_handshake.state == "countdown":
            self.active_handshake.cancel(reason="human_message_received")

        self.messages.append({"role": "human", "sender": "human", "content": human_message})
        queue: list[tuple[str, str]] = [
            (aid, human_message) for aid in (initial_speakers or self.members[:1]) if aid in self.members
        ]
        turn_outputs: list[dict[str, Any]] = []
        hops = 0

        while queue and hops < self.max_hops:
            agent_id, ask = queue.pop(0)
            hops += 1
            raw = speaker_fn(agent_id, list(self.messages), ask)
            visible, actions = extract_group_actions(raw)
            if visible.strip().upper() != "[PASS]" and visible.strip():
                msg = {"role": "agent", "sender": agent_id, "content": visible}
                self.messages.append(msg)
                turn_outputs.append(msg)

            for act in actions:
                if act.action == "invite_bot":
                    if act.agent_id not in self.members:
                        self.members.append(act.agent_id)
                    queue.append((act.agent_id, act.ask or human_message))
                elif act.action == "remove_bot":
                    self.members = [m for m in self.members if m != act.agent_id]
                    queue = [(a, q) for a, q in queue if a != act.agent_id]
                elif act.action == "handoff" and act.agent_id in self.members:
                    queue.append((act.agent_id, act.ask or human_message))

        return turn_outputs
