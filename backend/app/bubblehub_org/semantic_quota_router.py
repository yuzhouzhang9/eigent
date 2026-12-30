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
"""Zero-LLM Bilingual Semantic Intent + Quota Water-Level Model & Node Router.

Brings BubbleHub's semantic-and-quota joint routing into Eigent:
1. 0ms local character/word n-gram cosine similarity classifies prompts into 4 model tiers
   (`FAST_CHAT`, `PLANNING`, `DEEP_ENGINEERING`, `BATCH_LOW`) across Chinese and English.
2. Separates interactive low-latency pools from background batch pools and scores candidate
   compute/model nodes by real-time 5-hour / weekly remaining quota water-level, latency,
   and 429 cooldown state.
"""
from __future__ import annotations

import math
import time
from collections import Counter
from dataclasses import dataclass
from enum import Enum
from typing import Any


class ModelTier(str, Enum):
    FAST_CHAT = "fast_chat"
    PLANNING = "planning"
    DEEP_ENGINEERING = "deep_engineering"
    BATCH_LOW = "batch_low"


_PROTOTYPES: dict[ModelTier, list[str]] = {
    ModelTier.FAST_CHAT: [
        "你好 谢谢 确认 收到 状态怎么样 进展如何 快速查看 简单问一下 密码是什么",
        "hello thanks quick status check brief summary yes no ok got it",
    ],
    ModelTier.PLANNING: [
        "拆解任务 方案对齐 制定计划 里程碑 排期 多人协作 分工 评审 风险评估",
        "plan milestone decompose roadmap coordinate team review tradeoff alignment",
    ],
    ModelTier.DEEP_ENGINEERING: [
        "架构重构 内核算子 性能调优 源码分析 并发死锁 单元测试 调试报错 代码实现",
        "refactor architecture kernel benchmark triton cuda debug deadlock implement unit test",
    ],
    ModelTier.BATCH_LOW: [
        "定时巡检 批量清洗 归档日志 摘要压缩 每日汇总 例行检查",
        "scheduled cron batch digest archive summarize routine health check",
    ],
}


def _ngrams(text: str) -> Counter[str]:
    clean = " ".join(text.lower().split())
    grams: Counter[str] = Counter()
    for w in clean.split():
        grams[f"w:{w}"] += 1
    compact = clean.replace(" ", "")
    for n in (2, 3):
        for i in range(max(0, len(compact) - n + 1)):
            grams[f"c{n}:{compact[i:i+n]}"] += 1
    return grams


def _cosine(a: Counter[str], b: Counter[str]) -> float:
    if not a or not b:
        return 0.0
    dot = sum(v * b[k] for k, v in a.items() if k in b)
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb) if na > 0 and nb > 0 else 0.0


@dataclass
class QuotaNodeState:
    node_id: str
    pool: str  # interactive | background | both
    quota_5h_remaining_pct: float = 100.0
    quota_week_remaining_pct: float = 100.0
    base_latency_ms: float = 5000.0
    enabled: bool = True
    cooldown_until: float = 0.0


class SemanticQuotaRouter:
    """Joint semantic tier + real-time quota water-level router."""

    def __init__(self, nodes: list[QuotaNodeState], *, tier_models: dict[ModelTier, str] | None = None) -> None:
        self.nodes = {n.node_id: n for n in nodes}
        self.tier_models = tier_models or {
            ModelTier.FAST_CHAT: "fast-medium",
            ModelTier.PLANNING: "balanced-medium",
            ModelTier.DEEP_ENGINEERING: "reasoning-high",
            ModelTier.BATCH_LOW: "fast-low",
        }
        self._proto_vecs = {t: _ngrams(" ".join(samples)) for t, samples in _PROTOTYPES.items()}

    def classify_prompt(self, prompt: str, *, is_background: bool = False) -> tuple[ModelTier, float]:
        if is_background and len(prompt) < 120:
            return ModelTier.BATCH_LOW, 0.9
        vec = _ngrams(prompt)
        scores = {t: _cosine(vec, pvec) for t, pvec in self._proto_vecs.items()}
        best_tier, best_score = max(scores.items(), key=lambda kv: kv[1])
        # Structural complexity override for long code/error blocks
        if len(prompt) > 600 or "```" in prompt or "Traceback" in prompt:
            return ModelTier.DEEP_ENGINEERING, max(best_score, 0.75)
        if best_score < 0.03:
            return (ModelTier.FAST_CHAT if len(prompt) < 60 else ModelTier.PLANNING), 0.5
        return best_tier, round(best_score, 4)

    def mark_rate_limited(self, node_id: str, *, cooldown_sec: float = 2700.0, now: float | None = None) -> None:
        ts = time.time() if now is None else float(now)
        if node_id in self.nodes:
            self.nodes[node_id].cooldown_until = ts + cooldown_sec

    def route(self, prompt: str, *, interactive: bool = True, now: float | None = None) -> dict[str, Any]:
        ts = time.time() if now is None else float(now)
        tier, conf = self.classify_prompt(prompt, is_background=not interactive)
        wanted_pool = "interactive" if interactive else "background"

        candidates = [
            n
            for n in self.nodes.values()
            if n.enabled
            and n.cooldown_until <= ts
            and n.quota_5h_remaining_pct > 5.0
            and n.quota_week_remaining_pct > 5.0
            and n.pool in (wanted_pool, "both")
        ]
        if not candidates:
            candidates = [n for n in self.nodes.values() if n.enabled and n.cooldown_until <= ts]
        if not candidates:
            return {"ok": False, "error": "all_nodes_in_cooldown_or_disabled", "tier": tier.value}

        def _score(n: QuotaNodeState) -> float:
            water = 0.65 * n.quota_5h_remaining_pct + 0.35 * n.quota_week_remaining_pct
            lat_penalty = (n.base_latency_ms / 1000.0) * (3.2 if interactive else 0.5)
            return water - lat_penalty

        chosen = max(candidates, key=_score)
        return {
            "ok": True,
            "tier": tier.value,
            "model": self.tier_models[tier],
            "confidence": conf,
            "node_id": chosen.node_id,
            "quota_5h_remaining_pct": chosen.quota_5h_remaining_pct,
            "quota_week_remaining_pct": chosen.quota_week_remaining_pct,
        }
