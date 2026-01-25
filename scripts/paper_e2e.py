import json
import os
import sys
from pathlib import Path

import yaml

root = str(Path(__file__).resolve().parents[1])
if root not in sys.path:
    sys.path.append(root)

from src.config.global_config import set_config, get_config
from src.engine.trading_engine import TradingEngine
from src.execution.executor import Executor
from src.logger import logger
from src.policy.policy_manager import PolicyManager
from src.risk.guardrail import Guardrail
from src.state.position_manager import PositionManager


def load_config():
    config_path = Path(root) / "config.yml"
    with open(config_path, "r") as f:
        data = yaml.safe_load(f)
    set_config(data)
    return get_config()


def main():
    os.environ["BINANCE_MODE"] = "paper"
    app_config = load_config()

    position_manager = PositionManager(logger=logger, app_config=app_config)
    engine = TradingEngine(logger=logger, position_manager=position_manager)
    guardrail = Guardrail(logger=logger, app_config=app_config)
    policy_manager = PolicyManager(logger=logger, app_config=app_config)
    executor = Executor(logger=logger, app_config=app_config, position_manager=position_manager)

    policy = policy_manager.load()
    symbol = policy.get("param_overrides", {}).get("TrendPullbackStrategy", {}).get("symbols", ["BTCUSDT"])[0]
    current_price = 100.0
    state = {
        "current_time": "paper",
        "open_positions": [],
        "open_positions_count": 0,
        "current_total_pnl": 0.0,
        "equity": app_config["trading"]["simulated_total_portfolio_value"],
        "max_position_percentage": app_config["trading"].get("max_position_percentage", 0.1),
        "current_prices": {symbol: current_price},
        "indicators": {symbol: {"sma_20": current_price * 1.02}},
    }

    position_manager.binance_client.price_cache[symbol] = current_price
    executor.binance_client.price_cache[symbol] = current_price

    intents = engine.tick(state, policy)
    approved, rejected = guardrail.filter(intents, state, policy)
    if approved:
        executor.execute(approved)

    result = {
        "intents": [i.__dict__ for i in intents],
        "approved": [i.__dict__ for i in approved],
        "rejected": [i.__dict__ for i in rejected],
    }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
