import importlib.util
import os


def _load_module(module_path: str, module_name: str):
    spec = importlib.util.spec_from_file_location(module_name, module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_agent_config() -> dict:
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    config_path = os.path.join(root, "configs", "config_trading.py")
    module = _load_module(config_path, "config_trading")

    return {
        "use_hierarchical_agent": getattr(module, "use_hierarchical_agent", False),
        "mcp_tools_config": getattr(module, "mcp_tools_config", {}),
        "mode_tool_allowlists": getattr(module, "mode_tool_allowlists", {}),
        "voting_orchestrator_config": getattr(module, "voting_orchestrator_config", {}),
        "market_condition_agent_config": getattr(module, "market_condition_agent_config", {}),
        "volatility_screener_agent_config": getattr(module, "volatility_screener_agent_config", {}),
        "journaling_agent_config": getattr(module, "journaling_agent_config", {}),
        "risk_monitor_agent_config": getattr(module, "risk_monitor_agent_config", {}),
        "technical_voter_agent_config": getattr(module, "technical_voter_agent_config", {}),
        "trading_agent_config": getattr(module, "trading_agent_config", {}),
        "performance_reporter_agent_config": getattr(module, "performance_reporter_agent_config", {}),
    }
