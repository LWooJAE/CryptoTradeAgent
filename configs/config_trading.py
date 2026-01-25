_base_ = './base.py'

# General Config for Day Trading Strategy
tag = "day_trader"
concurrency = 1
workdir = "workdir_day_trader"
log_path = "log_day_trader.txt"
save_path = "dra_day_trader.jsonl"
use_local_proxy = False

use_hierarchical_agent = True

# Trading specific configurations
trading_config = dict(
    monitoring_interval_seconds=60, # How often the deterministic trade cycle runs
    supervisor_interval_minutes=15, # How often the LLM supervisor cycle runs
    journaling_interval_cycles=10, # How often the journaling agent runs (e.g., every 10 trade cycles)
    simulated_total_portfolio_value=10000.0, # Starting portfolio value for simulation
    max_position_percentage=0.10, # Max 10% of portfolio value per trade
    default_trade_value_usdt=100.0, # Default trade size in USDT
    daily_loss_limit_percentage=0.02, # 2% daily loss limit

    # Aggregate Risk Limits
    max_total_risk_pct=0.03, # Max 3% of equity at risk across all positions
    max_directional_bias_pct=0.15, # Max 15% notional value bias in one direction (e.g., long vs short)

    # Policy change limits (for LLM proposed changes)
    policy_change_min_hold_time_minutes=30, # Minimum time a policy must be active before another change
    policy_change_max_changes_per_day=5, # Maximum number of policy changes allowed per day
    policy_change_param_range_limit={ # % limits for parameter changes
        "max_positions": {"min": 0.5, "max": 2.0}, # e.g., max_positions can be changed by +/- 50-200%
        "default_trade_value_usdt": {"min": 0.8, "max": 1.2}, # e.g., trade value can be changed by +/- 20%
        "strategy_risk_pct_range": {"min": 0.5, "max": 2.0}, # e.g., strategy_risk_pct can be changed by +/- 50-200%
    }
)

# Dummy MCP config to satisfy create_agent function in agent.py
# Not actually used for this trading strategy.
mcp_tools_config = dict(
    mcpServers=[] # An empty list of servers to satisfy fastmcp's check
)

# --- AGENT DEFINITIONS FOR 'VOTING' ARCHITECTURE ---

# 1. Utility Agent: Market Condition
market_condition_agent_config = dict(
    type="general_agent",
    name="market_condition_agent",
    model_id='gpt-4.1',
    description="Checks the overall market condition (ACTIVE, NORMAL, FLAT).",
    max_steps=5,
    provide_run_summary=False,
    template_path="src/agent/market_condition_agent/prompts/market_condition_agent.yaml",
    tools=["get_market_condition_tool", "final_answer_tool"],
)

# 2. Utility Agent: Volatility Screener
volatility_screener_agent_config = dict(
    type="general_agent",
    name="volatility_screener_agent",
    model_id='gpt-4.1',
    description="Identifies and returns a list of crypto symbols with high short-term volatility.",
    max_steps=5,
    provide_run_summary=False,
    template_path="src/agent/volatility_screener_agent/prompts/volatility_screener_agent.yaml",
    tools=["get_volatile_symbols_tool"],
)

# 3. Utility Agent: Performance Reporter
performance_reporter_agent_config = dict(
    type="general_agent",
    name="performance_reporter_agent",
    model_id='gpt-4.1',
    description="Analyzes past crypto trade history and generates a performance report.",
    max_steps=5,
    provide_run_summary=False,
    template_path="src/agent/performance_reporter_agent/prompts/performance_reporter_agent.yaml",
    tools=["generate_performance_report_tool"],
)

# 4. Utility Agent: Trading Executor
trading_agent_config = dict(
    type="general_agent",
    name="trading_agent",
    model_id='gpt-5',
    description="Executes buy and sell orders for a crypto trade via its tools.",
    max_steps=5,
    provide_run_summary=False,
    template_path="src/agent/general_agent/prompts/general_agent.yaml",
    tools=["buy_crypto_tool", "sell_crypto_tool"],
)

# NEW - 8. Utility Agent: Journaling for Long-Term Memory
journaling_agent_config = dict(
    type="general_agent",
    name="journaling_agent",
    model_id='gpt-4.1',
    description="Analyzes recent trades and market events to generate insights and learnings, which are then saved to a long-term journal.",
    max_steps=5,
    provide_run_summary=False,
    template_path="src/agent/journaling_agent/prompts/journaling_agent.yaml",
    tools=["read_trade_history_tool", "append_to_journal_tool"],
)

# Utility Agent: Risk Monitor
risk_monitor_agent_config = dict(
    type="general_agent",
    name="risk_monitor_agent",
    model_id='gpt-5',
    description="Monitors live trading risk and recommends de-risking or halts.",
    max_steps=5,
    provide_run_summary=False,
    template_path="src/agent/risk_monitor_agent/prompts/risk_monitor_agent.yaml",
    tools=["final_answer_tool"],
)

# --- VOTER AGENTS ---

# 5. Voter Agent: Technical Analyst
technical_voter_agent_config = dict(
    type="general_agent",
    name="technical_voter_agent",
    model_id='gpt-5',
    description='Analyzes technical indicators (RSI, MACD, etc.) and provides a "BUY", "SELL", or "HOLD" vote.',
    max_steps=5,
    provide_run_summary=False,
    template_path="src/agent/voter_agents/prompts/technical_voter_agent.yaml",
    tools=["get_technical_indicators_tool"],
)



# --- MASTER ORCHESTRATOR ---

# 7. The Voting Orchestrator Planner
voting_orchestrator_config = dict(
    type="planning_agent",
    name="voting_orchestrator",
    model_id="gpt-5", # Use a more powerful model for orchestration
    description="The master trading agent. Gathers votes from specialist agents, makes a final decision, and executes trades.",
    max_steps=10,
    template_path="src/agent/planning_agent/prompts/voting_orchestrator.yaml",
    provide_run_summary=True,
    tools=["planning_tool", "generate_performance_report_tool", "signal_invalidation_check_tool"],
    managed_agents=[
        "technical_voter_agent",
        "trading_agent",
        "performance_reporter_agent" # For pre-trade analysis
    ]
)

# Mode-specific tool allowlists for LLM agents
# This is a critical security and architectural component
# If a tool is not in the allowlist for a given mode, the LLM agent will not be able to call it.
mode_tool_allowlists = {
    "research": [
        "get_market_condition_tool",
        "get_volatile_symbols_tool",
        "generate_performance_report_tool",
        "read_trade_history_tool",
        "append_to_journal_tool",
        "get_live_price_tool",
        "get_technical_indicators_tool",
        "simulate_trade_outcome_tool",
        "analyze_rsi_tool",
        "analyze_macd_tool",
        "buy_crypto_tool",  # Allowed for research/simulation
        "sell_crypto_tool", # Allowed for research/simulation
        "signal_invalidation_check_tool",
        "planning_tool", # For orchestrator
        "final_answer_tool", # For general agents
    ],
    "paper": [
        "get_market_condition_tool",
        "get_volatile_symbols_tool",
        "generate_performance_report_tool",
        "read_trade_history_tool",
        "append_to_journal_tool",
        "get_live_price_tool",
        "get_technical_indicators_tool",
        "simulate_trade_outcome_tool",
        "analyze_rsi_tool",
        "analyze_macd_tool",
        "technical_voter_agent",
        "performance_reporter_agent",
        # "buy_crypto_tool",  # Explicitly blocked in paper mode to enforce guardrail simulation
        # "sell_crypto_tool", # Explicitly blocked in paper mode to enforce guardrail simulation
        "signal_invalidation_check_tool",
        "planning_tool",
        "final_answer_tool",
    ],
    "live": [
        "get_market_condition_tool",
        "get_volatile_symbols_tool",
        "generate_performance_report_tool",
        "read_trade_history_tool",
        "append_to_journal_tool",
        "get_live_price_tool",
        "get_technical_indicators_tool",
        "simulate_trade_outcome_tool",
        "analyze_rsi_tool",
        "analyze_macd_tool",
        # "buy_crypto_tool",  # ABSOLUTELY BLOCKED IN LIVE MODE
        # "sell_crypto_tool", # ABSOLUTELY BLOCKED IN LIVE MODE
        "signal_invalidation_check_tool",
        "planning_tool",
        "final_answer_tool",
    ]
}
