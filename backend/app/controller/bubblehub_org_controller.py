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
"""FastAPI endpoints exposing BubbleHub multi-human org, semantic quota routing, and task DAG."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.bubblehub_org.semantic_quota_router import QuotaNodeState, SemanticQuotaRouter

router = APIRouter(prefix="/org", tags=["BubbleHub Org"])


class NodeInput(BaseModel):
    node_id: str
    pool: str = "both"
    quota_5h_remaining_pct: float = 100.0
    quota_week_remaining_pct: float = 100.0
    base_latency_ms: float = 5000.0
    enabled: bool = True


class RouteModelRequest(BaseModel):
    prompt: str
    interactive: bool = True
    nodes: list[NodeInput] = Field(default_factory=list)


@router.post("/route-model")
async def route_model_by_semantics_and_quota(req: RouteModelRequest) -> dict[str, Any]:
    """Zero-LLM bilingual semantic tiering + real-time quota water-level node routing."""
    nodes = [
        QuotaNodeState(
            node_id=n.node_id,
            pool=n.pool,
            quota_5h_remaining_pct=n.quota_5h_remaining_pct,
            quota_week_remaining_pct=n.quota_week_remaining_pct,
            base_latency_ms=n.base_latency_ms,
            enabled=n.enabled,
        )
        for n in (req.nodes or [QuotaNodeState(node_id="local", pool="both")])
    ]
    rtr = SemanticQuotaRouter(nodes)
    return rtr.route(req.prompt, interactive=req.interactive)
