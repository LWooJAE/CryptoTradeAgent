# Model Selection Notes (LLM Cost/Quality)

Current direction:
- Keep GPT-5 for orchestration and policy-level decisions.
- Use cheaper models for routine tools:
  - market condition, volatility screening
  - journaling, performance reporting

Rationale:
- GPT-5 is strongest for multi-step reasoning/tool routing.
- Non-critical agents can downgrade without major quality loss.

Next step (when ready):
- Decide per-agent model IDs and update configs in `configs/config_trading.py`.
