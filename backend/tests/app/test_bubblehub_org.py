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
"""Unit tests for the BubbleHub -> Eigent organizational & routing feature branch."""
from __future__ import annotations

import importlib.util
import pathlib
import sys
import tempfile
import types
import unittest

BACKEND_DIR = pathlib.Path(__file__).resolve().parents[2]
PKG_DIR = BACKEND_DIR / "app" / "bubblehub_org"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

try:
    from app.bubblehub_org import (
        AgentCategory,
        ContractHandshake,
        EdgeKind,
        HumanPrincipal,
        ModelTier,
        OrgAgentProfile,
        OrgIdentityRegistry,
        OrgTaskDAG,
        QuotaNodeState,
        ReviewVerdict,
        SemanticQuotaRouter,
        SequentialRelayGroup,
        extract_group_actions,
    )
    from app.bubblehub_org.org_task_dag import TaskNode
except ModuleNotFoundError:
    # Allow running isolated unit tests without FastAPI installed (matching Eigent's run_isolated.py style)
    if "app" not in sys.modules:
        app_pkg = types.ModuleType("app")
        app_pkg.__path__ = [str(BACKEND_DIR / "app")]
        sys.modules["app"] = app_pkg
    from app.bubblehub_org import (
        AgentCategory,
        ContractHandshake,
        EdgeKind,
        HumanPrincipal,
        ModelTier,
        OrgAgentProfile,
        OrgIdentityRegistry,
        OrgTaskDAG,
        QuotaNodeState,
        ReviewVerdict,
        SemanticQuotaRouter,
        SequentialRelayGroup,
        extract_group_actions,
    )
    from app.bubblehub_org.org_task_dag import TaskNode


class TestBubbleHubOrgForEigent(unittest.TestCase):
    def test_multi_human_twin_symmetry_and_direction_uniqueness(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            reg = OrgIdentityRegistry(pathlib.Path(td))
            alice = HumanPrincipal("alice", "Alice", twin_agent_id="twin-alice")
            bob = HumanPrincipal("bob", "Bob", twin_agent_id="twin-bob")
            reg.register_human(alice)
            reg.register_human(bob)
            reg.register_agent(OrgAgentProfile("twin-alice", "Alice Twin", AgentCategory.TWIN, owner_user_id="alice"))
            reg.register_agent(OrgAgentProfile("twin-bob", "Bob Twin", AgentCategory.TWIN, owner_user_id="bob"))
            reg.register_agent(OrgAgentProfile("opt-kernel", "Kernel Lead", AgentCategory.DIRECTION_OPT, optimization_direction="gpu-kernels"))

            # Symmetric private memory isolation
            reg.assert_private_memory_access("twin-alice", alice)
            with self.assertRaises(PermissionError):
                reg.assert_private_memory_access("twin-alice", bob)
            with self.assertRaises(PermissionError):
                reg.assert_private_memory_access("twin-bob", alice)

            # Duplicate optimization direction rejected
            with self.assertRaises(ValueError):
                reg.register_agent(OrgAgentProfile("opt-dup", "Dup Lead", AgentCategory.DIRECTION_OPT, optimization_direction="gpu-kernels"))

            # Per-(agent, user) session isolation
            d_a = reg.session_space_dir("opt-kernel", "alice")
            d_b = reg.session_space_dir("opt-kernel", "bob")
            self.assertNotEqual(d_a, d_b)
            self.assertTrue(d_a.is_dir() and d_b.is_dir())

    def test_sequential_relay_group_actions_and_lazy_consent_handshake(self) -> None:
        vis, acts = extract_group_actions(
            'Inviting paper lead.\n```group-action\n{"action":"invite_bot","agent_id":"paper-lead","ask":"Share benchmark spec"}\n```'
        )
        self.assertEqual(vis, "Inviting paper lead.")
        self.assertEqual(len(acts), 1)
        self.assertEqual(acts[0].agent_id, "paper-lead")

        grp = SequentialRelayGroup(["node-lead", "kernel-lead", "idle-bot"], max_hops=4)
        order: list[str] = []

        def _speak(aid: str, history: list[dict], ask: str) -> str:
            order.append(aid)
            if aid == "node-lead":
                return (
                    "H100 node ready; inviting paper-lead and removing idle-bot.\n"
                    "```group-action\n"
                    '[{"action":"invite_bot","agent_id":"paper-lead","ask":"Provide target shape"},'
                    '{"action":"remove_bot","agent_id":"idle-bot","reason":"not needed"}]\n'
                    "```"
                )
            if aid == "paper-lead":
                return (
                    "Target shape locked: 2K N=16384 D=128.\n"
                    "```group-action\n"
                    '{"action":"handoff","agent_id":"kernel-lead","ask":"Start H100 run"}\n'
                    "```"
                )
            if aid == "kernel-lead":
                return "Starting H100 benchmark now."
            return "[PASS]"

        out = grp.run_human_turn("Coordinate H100 kernel run", speaker_fn=_speak)
        self.assertEqual(order, ["node-lead", "paper-lead", "kernel-lead"])
        self.assertEqual(len(out), 3)
        self.assertIn("paper-lead", grp.members)
        self.assertNotIn("idle-bot", grp.members)

        # Contract handshake -> unanimous ACK -> 120s lazy consent -> human interruption cancels
        hs = ContractHandshake("Run H100 kernel benchmark", members=["node-lead", "kernel-lead"], auto_dispatch_delay_sec=120.0)
        grp.active_handshake = hs
        self.assertEqual(hs.sign("node-lead", "ACK", now=1000.0), "signing")
        self.assertEqual(hs.sign("kernel-lead", "ACK", now=1001.0), "countdown")
        self.assertFalse(hs.poll_auto_dispatch(now=1100.0))
        # Human reply cancels countdown immediately
        grp.run_human_turn("Wait, also include H200", speaker_fn=lambda *_: "[PASS]")
        self.assertEqual(hs.state, "cancelled")

        # Fresh handshake auto-dispatches after 120s silence
        hs2 = ContractHandshake("Run H100 + H200", members=["node-lead", "kernel-lead"], auto_dispatch_delay_sec=120.0)
        hs2.sign("node-lead", "ACK", now=2000.0)
        hs2.sign("kernel-lead", "ACK", now=2000.0)
        self.assertTrue(hs2.poll_auto_dispatch(now=2121.0))
        self.assertEqual(hs2.state, "dispatched")

    def test_bilingual_semantic_quota_router_and_failover(self) -> None:
        rtr = SemanticQuotaRouter(
            [
                QuotaNodeState("edge-fast", pool="interactive", quota_5h_remaining_pct=85.0, quota_week_remaining_pct=90.0, base_latency_ms=3500.0),
                QuotaNodeState("local-main", pool="both", quota_5h_remaining_pct=95.0, quota_week_remaining_pct=92.0, base_latency_ms=11000.0),
                QuotaNodeState("batch-worker", pool="background", quota_5h_remaining_pct=98.0, quota_week_remaining_pct=95.0, base_latency_ms=7000.0),
            ]
        )
        r_fast = rtr.route("你好，帮我快速查看当前状态", interactive=True, now=100.0)
        self.assertTrue(r_fast["ok"])
        self.assertEqual(r_fast["tier"], ModelTier.FAST_CHAT.value)
        self.assertEqual(r_fast["node_id"], "edge-fast")

        r_deep = rtr.route("Please refactor the Triton CUDA kernel and debug the concurrency deadlock with unit tests", interactive=True, now=100.0)
        self.assertEqual(r_deep["tier"], ModelTier.DEEP_ENGINEERING.value)

        # Rate-limit edge-fast -> automatically fails over to local-main
        rtr.mark_rate_limited("edge-fast", cooldown_sec=1800.0, now=100.0)
        r_fo = rtr.route("quick status check", interactive=True, now=110.0)
        self.assertEqual(r_fo["node_id"], "local-main")

        # Background pool picks batch-worker
        r_bg = rtr.route("scheduled cron batch digest archive", interactive=False, now=110.0)
        self.assertEqual(r_bg["node_id"], "batch-worker")

    def test_org_task_dag_unlock_critical_path_circuit_breaker_and_merge_split(self) -> None:
        dag = OrgTaskDAG(max_reject_streak=3)
        dag.add_task(TaskNode("PARENT", "G-INFRA", "Release v2", "chief"))
        dag.add_task(TaskNode("S1", "G-INFRA", "Build Kernel", "kernel-lead", status="in_progress"))
        dag.add_task(TaskNode("S2", "G-INFRA", "Run Bench", "eval-lead", status="pending"))
        dag.add_task(TaskNode("P1", "G-PAPER", "Update Paper Table", "paper-lead", status="pending"))

        dag.add_edge("S1", "PARENT", EdgeKind.SUBTASK_OF)
        dag.add_edge("S2", "PARENT", EdgeKind.SUBTASK_OF)
        dag.add_edge("S1", "S2", EdgeKind.DEPENDS_ON)
        dag.add_edge("S2", "P1", EdgeKind.CROSS_GRAPH_FEEDS)

        self.assertEqual(dag.critical_path(), ["S1", "S2", "P1"])
        self.assertEqual(dag.blast_radius("S1"), ["P1", "S2"])

        # Evaluator cannot merge main; only code_chief can merge PASS_FOR_CODE_CHIEF
        dag.record_review_verdict("S1", ReviewVerdict.PASS_FOR_CODE_CHIEF, actor_role="evaluator")
        with self.assertRaises(PermissionError):
            dag.merge_approved("S1", actor_role="evaluator", merged_sha="abc1234")

        m = dag.merge_approved("S1", actor_role="code_chief", merged_sha="abc1234")
        self.assertEqual(m["unlocked"], ["S2"])
        self.assertEqual(m["updated_parents"]["PARENT"], 50)
        self.assertEqual(dag.nodes["S2"].status, "ready")

        # 3 consecutive rejects trip circuit breaker on S2
        for _ in range(2):
            r = dag.record_review_verdict("S2", ReviewVerdict.REJECT_REWORK, actor_role="evaluator")
            self.assertFalse(r["circuit_open"])
        r3 = dag.record_review_verdict("S2", ReviewVerdict.REJECT_REWORK, actor_role="evaluator")
        self.assertTrue(r3["circuit_open"])
        self.assertEqual(dag.nodes["S2"].status, "circuit_open")

    def test_two_tier_auto_loop_silent_kernel_and_goal_evolution(self) -> None:
        from app.bubblehub_org import GoalEvolutionLoopManager, GoalLoopState, SilentKernelLoop

        sk = SilentKernelLoop()
        sk.register_probe("memory", "Memory Kernel", lambda: {"ok": True, "summary": "ok"})
        sk.register_probe("hands", "Hands Kernel", lambda: {"ok": False, "summary": "pool degraded"})
        t = sk.tick()
        self.assertEqual(t["llm_tokens_used"], 0)
        self.assertFalse(t["all_green"])
        self.assertEqual(len(t["alerts"]), 1)

        mgr = GoalEvolutionLoopManager()
        mgr.register(GoalLoopState("loop_perf", "Kernel Perf", "Reach 20x", target_metric=20.0, interval_sec=60.0, max_stagnant_rounds=2))
        # Busy hands -> sleeps at 0 LLM cost
        s0 = mgr.run_round("loop_perf", executor_fn=lambda s: {"ok": True}, verifier_fn=lambda s: {"passed": True, "metric": 10.0}, now=100.0, has_free_hand=False)
        self.assertTrue(s0["skipped"])

        # Round 1 improves to 12.0x; Rounds 2-3 stagnant -> circuit_open + independent critique
        critiques: list[str] = []
        r1 = mgr.run_round("loop_perf", executor_fn=lambda s: {"ok": True}, verifier_fn=lambda s: {"passed": True, "metric": 12.0}, now=100.0)
        self.assertTrue(r1["improved"])
        r2 = mgr.run_round("loop_perf", executor_fn=lambda s: {"ok": True}, verifier_fn=lambda s: {"passed": True, "metric": 12.0}, now=200.0)
        self.assertFalse(r2["tripped"])
        r3 = mgr.run_round(
            "loop_perf",
            executor_fn=lambda s: {"ok": True},
            verifier_fn=lambda s: {"passed": True, "metric": 12.0},
            evaluator_fn=lambda s, ctx: critiques.append("stagnant") or "stagnant",
            now=300.0,
        )
        self.assertTrue(r3["tripped"])
        self.assertEqual(r3["status"], "circuit_open")
        self.assertEqual(len(critiques), 1)


if __name__ == "__main__":
    unittest.main()
