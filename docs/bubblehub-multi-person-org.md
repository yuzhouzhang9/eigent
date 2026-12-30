# BubbleHub → Eigent Organizational & Routing Extension (`feat/bubblehub-org-and-routing`)

This feature branch contributes BubbleHub's production multi-person organizational primitives into
Eigent's backend (`backend/app/bubblehub_org/`) while respecting Eigent's `docs/product-terminology.md`
and zero-extra-dependency runtime hygiene:

1. **Equal Multi-Human Identity & Personal Digital Twin Isolation (`multi_human_twins.py`)**
   - Models every human as an equal `HumanPrincipal` (no owner/member hierarchy).
   - Isolates Session storage per `(agent_id, user_id)` and symmetrically protects each person's
     Personal Digital Twin (`AgentCategory.TWIN`) private memory (`MEMORY.md`) from all other humans.
   - Organizes non-twin agents into 4 orthogonal operational categories (`chief`, `pm`, `direction_opt`, `ops`)
     with uniqueness enforcement on `optimization_direction`.

2. **Sequential Relay Group Collaboration & Lazy-Consent Handshake (`sequential_relay_group.py`)**
   - Replaces blind parallel worker repetition with ordered sequential relay turns (`[PASS]` silent skip
     when prior speakers already covered the point) and live ````group-action```` execution
     (`invite_bot`, `remove_bot`, `handoff`, bounded by `max_hops`).
   - Adds `ContractHandshake` (`rev` + SHA-256 `contract_hash`, lightweight `ACK`/`NACK` signing,
     `needs_you` escalation on conflict, and 120s lazy-consent auto-dispatch immediately cancelled
     by any human message).

3. **Zero-LLM Bilingual Semantic & Quota Water-Level Router (`semantic_quota_router.py`)**
   - Classifies Chinese/English prompts in <1ms via local n-gram cosine similarity into 4 model tiers
     (`FAST_CHAT`, `PLANNING`, `DEEP_ENGINEERING`, `BATCH_LOW`).
   - Routes across interactive vs background pools using real-time 5-hour/weekly remaining quota
     water-levels, latency penalties, and 429 cooldown failover.

4. **Multi-Graph Task DAG, Critical Path & Separation of Merge Authority (`org_task_dag.py`)**
   - Supports cross-graph dependencies across 8 semantic edge types (`depends_on`, `subtask_of`,
     `cross_graph_feeds`, `blocks_release`, etc.) with automatic downstream unlocking, parent progress
     rollup, `critical_path()`, and `blast_radius()`.
   - Enforces a 3-consecutive-reject circuit breaker and strict separation of duties: evaluators only
     emit `PASS_FOR_CODE_CHIEF` / `REJECT_REWORK`; only `code_chief` merges into `main`.
