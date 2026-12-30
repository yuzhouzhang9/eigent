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
"""Two-Tier Background Auto-Loop Engine (Silent 0-LLM Kernel + Self-Evolving Goal Loops).

Separates background automation cleanly to prevent multi-agent bureaucracy and runaway token burn:
1. `SilentKernelLoop`: pure 0-LLM deterministic probes for memory/context, hands/nodes,
   code/security gates, and task DAG health — emitting a compact status bar and alerting only on failure.
2. `GoalEvolutionLoop`: long-running goal-driven self-evolution loops backed by 4 pillars:
   0-LLM wake gate, isolated execution, objective hard verifier, and stagnation/failure circuit
   breaker with independent milestone critique.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class KernelProbeResult:
    loop_id: str
    label: str
    ok: bool
    summary: str
    metrics: dict[str, Any] = field(default_factory=dict)


class SilentKernelLoop:
    """Tier 1: 0-LLM deterministic kernel loop replacing chatty administrative roles."""

    def __init__(self) -> None:
        self._probes: dict[str, tuple[str, Callable[[], dict[str, Any]]]] = {}

    def register_probe(self, loop_id: str, label: str, fn: Callable[[], dict[str, Any]]) -> None:
        self._probes[loop_id] = (label, fn)

    def tick(self) -> dict[str, Any]:
        results: list[dict[str, Any]] = []
        alerts: list[dict[str, Any]] = []
        for lid, (label, fn) in sorted(self._probes.items()):
            try:
                raw = fn() or {}
                ok = bool(raw.get("ok", True))
                summary = str(raw.get("summary") or ("healthy" if ok else "degraded"))
                metrics = {k: v for k, v in raw.items() if k not in ("ok", "summary")}
            except Exception as exc:
                ok = False
                summary = f"{type(exc).__name__}: {exc}"
                metrics = {}
            rec = {"loop_id": lid, "label": label, "ok": ok, "summary": summary, "metrics": metrics}
            results.append(rec)
            if not ok:
                alerts.append(rec)
        return {"ok": True, "all_green": len(alerts) == 0, "llm_tokens_used": 0, "loops": results, "alerts": alerts}


@dataclass
class GoalLoopState:
    loop_id: str
    title: str
    objective: str
    target_metric: float | None = None
    higher_is_better: bool = True
    interval_sec: float = 1800.0
    max_fail_streak: int = 3
    max_stagnant_rounds: int = 2
    status: str = "sleeping"  # sleeping | paused | circuit_open | achieved
    rounds_completed: int = 0
    best_metric: float | None = None
    fail_streak: int = 0
    stagnant_streak: int = 0
    last_run_at: float = 0.0
    steering_note: str = ""
    needs_you_reason: str = ""


class GoalEvolutionLoopManager:
    """Tier 2: Governed self-evolving goal loops with 0-LLM wake gates and hard verifiers."""

    def __init__(self) -> None:
        self.loops: dict[str, GoalLoopState] = {}

    def register(self, state: GoalLoopState) -> GoalLoopState:
        self.loops[state.loop_id] = state
        return state

    def should_wake(
        self,
        loop_id: str,
        *,
        now: float | None = None,
        has_free_hand: bool = True,
        repo_changed: bool = False,
        force: bool = False,
    ) -> tuple[bool, str]:
        st = self.loops[loop_id]
        if st.status in ("paused", "circuit_open", "achieved"):
            return False, f"status:{st.status}"
        if force:
            return True, "manual_trigger"
        if not has_free_hand:
            return False, "hands_pool_busy"
        if repo_changed:
            return True, "repo_changed"
        ts = time.time() if now is None else float(now)
        if st.rounds_completed > 0 and (ts - st.last_run_at) < st.interval_sec:
            return False, "cooldown_active"
        return True, "scheduled_goal_progression"

    def run_round(
        self,
        loop_id: str,
        *,
        executor_fn: Callable[[GoalLoopState], dict[str, Any]],
        verifier_fn: Callable[[GoalLoopState], dict[str, Any]],
        evaluator_fn: Callable[[GoalLoopState, dict[str, Any]], str] | None = None,
        now: float | None = None,
        has_free_hand: bool = True,
        repo_changed: bool = False,
        force: bool = False,
    ) -> dict[str, Any]:
        ts = time.time() if now is None else float(now)
        wake, reason = self.should_wake(loop_id, now=ts, has_free_hand=has_free_hand, repo_changed=repo_changed, force=force)
        if not wake:
            return {"ok": True, "skipped": True, "reason": reason}

        st = self.loops[loop_id]
        exec_res = executor_fn(st) or {}
        ver_res = verifier_fn(st) or {}
        passed = bool(exec_res.get("ok", True)) and bool(ver_res.get("passed", False))
        metric = ver_res.get("metric")

        improved = False
        if passed:
            if metric is not None:
                val = float(metric)
                if st.best_metric is None:
                    improved = True
                    st.best_metric = val
                elif (st.higher_is_better and val > st.best_metric + 1e-9) or ((not st.higher_is_better) and val < st.best_metric - 1e-9):
                    improved = True
                    st.best_metric = val
            else:
                improved = True

        st.rounds_completed += 1
        st.last_run_at = ts
        st.steering_note = ""
        st.fail_streak = 0 if passed else st.fail_streak + 1
        st.stagnant_streak = 0 if improved else (st.stagnant_streak + 1 if passed else st.stagnant_streak)

        target_met = (
            passed
            and st.target_metric is not None
            and st.best_metric is not None
            and ((st.best_metric >= st.target_metric) if st.higher_is_better else (st.best_metric <= st.target_metric))
        )
        tripped = st.fail_streak >= st.max_fail_streak or st.stagnant_streak >= st.max_stagnant_rounds
        st.status = "achieved" if target_met else ("circuit_open" if tripped else "sleeping")
        st.needs_you_reason = "circuit_breaker_tripped" if tripped else ""

        critique = ""
        if evaluator_fn and (target_met or tripped):
            critique = str(evaluator_fn(st, {"exec": exec_res, "verifier": ver_res}) or "")

        return {
            "ok": True,
            "skipped": False,
            "passed": passed,
            "improved": improved,
            "metric": metric,
            "best_metric": st.best_metric,
            "status": st.status,
            "tripped": tripped,
            "evaluator_critique": critique,
        }
