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
"""Multi-Graph Task DAG, Critical Path/Blast Radius, 3-Reject Circuit Breaker & Merge Split.

Brings BubbleHub's organizational task graph & governance separation into Eigent:
1. Multi-graph task nodes (`graph_id`, `task_id`) connected by 8 typed semantic edges.
2. `complete_and_unlock_downstream()`: finishing an upstream node auto-unlocks satisfied
   `depends_on` tasks to `ready` and rolls up parent `subtask_of` progress percentages.
3. `critical_path()` and `blast_radius(task_id)` impact analysis.
4. Strict 3-consecutive-reject circuit breaker + separation of duties:
   - Evaluator can ONLY issue `PASS_FOR_CODE_CHIEF` / `REJECT_REWORK` (never merges `main`).
   - Only `code_chief` can execute `merge_approved()` with explicit rollback SHA tracking.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class EdgeKind(str, Enum):
    DEPENDS_ON = "depends_on"
    SUBTASK_OF = "subtask_of"
    HANDOFFS_TO = "handoffs_to"
    CROSS_GRAPH_FEEDS = "cross_graph_feeds"
    SHARED_PROTOCOL = "shared_protocol"
    CROSS_GRAPH_BLOCKS = "cross_graph_blocks"
    BLOCKS_RELEASE = "blocks_release"
    SUPERSEDES = "supersedes"


class ReviewVerdict(str, Enum):
    PASS_FOR_CODE_CHIEF = "PASS_FOR_CODE_CHIEF"
    REJECT_REWORK = "REJECT_REWORK"


@dataclass
class TaskNode:
    task_id: str
    graph_id: str
    title: str
    owner_agent: str
    status: str = "pending"  # pending | ready | in_progress | in_review | done | circuit_open
    reject_streak: int = 0
    circuit_open: bool = False
    progress_pct: int = 0
    review_verdict: str = ""
    merged_sha: str = ""


@dataclass(frozen=True)
class TaskEdge:
    src_id: str  # upstream / child
    dst_id: str  # downstream / parent
    kind: EdgeKind


class OrgTaskDAG:
    """In-memory / serializable organizational multi-graph task DAG."""

    def __init__(self, *, max_reject_streak: int = 3) -> None:
        self.max_reject_streak = max(1, int(max_reject_streak))
        self.nodes: dict[str, TaskNode] = {}
        self.edges: list[TaskEdge] = []

    def add_task(self, node: TaskNode) -> TaskNode:
        self.nodes[node.task_id] = node
        return node

    def add_edge(self, src_id: str, dst_id: str, kind: EdgeKind) -> TaskEdge:
        if src_id not in self.nodes or dst_id not in self.nodes:
            raise KeyError("Both src_id and dst_id must exist in OrgTaskDAG")
        edge = TaskEdge(src_id, dst_id, kind)
        if edge not in self.edges:
            self.edges.append(edge)
        return edge

    def upstream_deps(self, task_id: str) -> list[str]:
        return [e.src_id for e in self.edges if e.dst_id == task_id and e.kind is EdgeKind.DEPENDS_ON]

    def complete_and_unlock_downstream(self, task_id: str) -> dict[str, Any]:
        node = self.nodes[task_id]
        node.status = "done"
        node.progress_pct = 100
        node.circuit_open = False

        unlocked: list[str] = []
        for e in self.edges:
            if e.src_id == task_id and e.kind is EdgeKind.DEPENDS_ON:
                ds = self.nodes[e.dst_id]
                if ds.status == "pending" and all(self.nodes[u].status == "done" for u in self.upstream_deps(ds.task_id)):
                    ds.status = "ready"
                    unlocked.append(ds.task_id)

        # Roll up subtask_of parent progress
        updated_parents: dict[str, int] = {}
        for e in self.edges:
            if e.src_id == task_id and e.kind is EdgeKind.SUBTASK_OF:
                parent = self.nodes[e.dst_id]
                children = [self.nodes[ce.src_id] for ce in self.edges if ce.dst_id == parent.task_id and ce.kind is EdgeKind.SUBTASK_OF]
                if children:
                    pct = round(sum(c.progress_pct for c in children) / len(children))
                    parent.progress_pct = pct
                    if pct == 100:
                        parent.status = "done"
                    updated_parents[parent.task_id] = pct

        return {"ok": True, "completed": task_id, "unlocked": unlocked, "updated_parents": updated_parents}

    def blast_radius(self, task_id: str) -> list[str]:
        """Return all transitive downstream tasks impacted if `task_id` slips or changes."""
        impact_kinds = {EdgeKind.DEPENDS_ON, EdgeKind.CROSS_GRAPH_FEEDS, EdgeKind.CROSS_GRAPH_BLOCKS, EdgeKind.BLOCKS_RELEASE}
        seen: set[str] = set()
        q: deque[str] = deque([task_id])
        while q:
            cur = q.popleft()
            for e in self.edges:
                if e.src_id == cur and e.kind in impact_kinds and e.dst_id not in seen:
                    seen.add(e.dst_id)
                    q.append(e.dst_id)
        return sorted(seen)

    def critical_path(self) -> list[str]:
        """Compute longest dependency chain across all graphs."""
        dep_adj: dict[str, list[str]] = {tid: [] for tid in self.nodes}
        for e in self.edges:
            if e.kind in (EdgeKind.DEPENDS_ON, EdgeKind.CROSS_GRAPH_FEEDS, EdgeKind.BLOCKS_RELEASE):
                dep_adj[e.src_id].append(e.dst_id)

        memo: dict[str, list[str]] = {}

        def _dfs(tid: str, visiting: set[str]) -> list[str]:
            if tid in memo:
                return memo[tid]
            if tid in visiting:
                return [tid]
            visiting.add(tid)
            best_tail: list[str] = []
            for nxt in dep_adj.get(tid, []):
                cand = _dfs(nxt, visiting)
                if len(cand) > len(best_tail):
                    best_tail = cand
            visiting.remove(tid)
            memo[tid] = [tid] + best_tail
            return memo[tid]

        best: list[str] = []
        for tid in self.nodes:
            path = _dfs(tid, set())
            if len(path) > len(best):
                best = path
        return best

    def record_review_verdict(self, task_id: str, verdict: ReviewVerdict, *, actor_role: str = "evaluator") -> dict[str, Any]:
        if actor_role != "evaluator":
            raise PermissionError("Only independent evaluator role may issue review verdicts")
        node = self.nodes[task_id]
        node.review_verdict = verdict.value
        if verdict is ReviewVerdict.REJECT_REWORK:
            node.reject_streak += 1
            if node.reject_streak >= self.max_reject_streak:
                node.circuit_open = True
                node.status = "circuit_open"
            else:
                node.status = "in_progress"
        else:
            node.reject_streak = 0
            node.status = "in_review"
        return {
            "ok": True,
            "task_id": task_id,
            "verdict": verdict.value,
            "reject_streak": node.reject_streak,
            "circuit_open": node.circuit_open,
        }

    def merge_approved(self, task_id: str, *, actor_role: str, merged_sha: str) -> dict[str, Any]:
        """Strict separation of duties: evaluator NEVER merges; only code_chief merges PASS_FOR_CODE_CHIEF."""
        if actor_role != "code_chief":
            raise PermissionError("Separation of duties: only code_chief may merge into main")
        node = self.nodes[task_id]
        if node.review_verdict != ReviewVerdict.PASS_FOR_CODE_CHIEF.value:
            raise ValueError(f"Task '{task_id}' has not passed independent evaluation")
        node.merged_sha = merged_sha
        unlock_res = self.complete_and_unlock_downstream(task_id)
        return {"ok": True, "task_id": task_id, "merged_sha": merged_sha, **unlock_res}
