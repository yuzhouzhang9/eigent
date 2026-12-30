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
"""Multi-human equal identity, personal digital twin isolation, and orthogonal agent categories.

Brings BubbleHub's multi-person organizational model into Eigent:
- Every human user is a first-class equal `HumanPrincipal` (no owner/member hierarchy).
- Conversations and attachments isolate physically by `(agent_id, user_id)`.
- Each person may own a dedicated Personal Digital Twin (`AgentCategory.TWIN`) whose
  private memory (`MEMORY.md`) is symmetrically protected from all other humans.
- Non-twin agents divide cleanly into 4 orthogonal operational categories:
  `chief`, `pm`, `direction_opt`, and `ops`.
"""
from __future__ import annotations

import pathlib
from dataclasses import dataclass, field
from enum import Enum


class AgentCategory(str, Enum):
    TWIN = "twin"
    CHIEF = "chief"
    PM = "pm"
    DIRECTION_OPT = "direction_opt"
    OPS = "ops"


@dataclass(frozen=True)
class HumanPrincipal:
    """First-class human identity with no privilege hierarchy."""

    user_id: str
    display_name: str
    twin_agent_id: str = ""


@dataclass(frozen=True)
class OrgAgentProfile:
    agent_id: str
    display_name: str
    category: AgentCategory
    owner_user_id: str = ""
    optimization_direction: str = ""
    north_star_metric: str = ""
    self_owned_permissions: tuple[str, ...] = field(default_factory=tuple)


class OrgIdentityRegistry:
    """Registry enforcing personal-twin memory symmetry and per-(agent, user) session isolation."""

    def __init__(self, spaces_root: pathlib.Path) -> None:
        self.spaces_root = pathlib.Path(spaces_root)
        self._humans: dict[str, HumanPrincipal] = {}
        self._agents: dict[str, OrgAgentProfile] = {}

    def register_human(self, human: HumanPrincipal) -> None:
        self._humans[human.user_id] = human

    def register_agent(self, profile: OrgAgentProfile) -> None:
        if profile.category is AgentCategory.TWIN and not profile.owner_user_id:
            raise ValueError("Personal twin agent must bind an owner_user_id")
        if profile.category is AgentCategory.DIRECTION_OPT and profile.optimization_direction:
            for existing in self._agents.values():
                if (
                    existing.agent_id != profile.agent_id
                    and existing.category is AgentCategory.DIRECTION_OPT
                    and existing.optimization_direction == profile.optimization_direction
                ):
                    raise ValueError(f"Duplicate optimization_direction: {profile.optimization_direction}")
        self._agents[profile.agent_id] = profile

    def assert_private_memory_access(self, agent_id: str, requester: HumanPrincipal) -> None:
        """Symmetrically protect each person's twin private memory from any other human."""
        prof = self._agents.get(agent_id)
        if not prof:
            raise KeyError(f"Unknown agent_id: {agent_id}")
        if prof.category is AgentCategory.TWIN and prof.owner_user_id != requester.user_id:
            raise PermissionError(
                f"Private twin memory of '{agent_id}' belongs exclusively to user '{prof.owner_user_id}'"
            )

    def session_space_dir(self, agent_id: str, user_id: str) -> pathlib.Path:
        """Return isolated per-(agent_id, user_id) directory preventing cross-human context leakage."""
        safe_agent = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in agent_id)
        safe_user = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in user_id)
        path = self.spaces_root / "agents" / safe_agent / "sessions" / "users" / safe_user
        path.mkdir(parents=True, exist_ok=True)
        return path

    def list_by_category(self) -> dict[str, list[OrgAgentProfile]]:
        grouped: dict[str, list[OrgAgentProfile]] = {c.value: [] for c in AgentCategory}
        for prof in self._agents.values():
            grouped[prof.category.value].append(prof)
        return grouped
