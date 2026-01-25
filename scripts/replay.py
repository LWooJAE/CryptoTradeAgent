import argparse
import json
import os
import sys
from pathlib import Path

root = str(Path(__file__).resolve().parents[1])
if root not in sys.path:
    sys.path.append(root)

from src.engine.trading_engine import TradingEngine
from src.logger import logger


def load_json(path: str) -> dict:
    with open(path, "r") as f:
        return json.load(f)


def intents_to_dicts(intents):
    items = []
    for intent in intents:
        items.append(
            {
                "symbol": intent.symbol,
                "order_type": intent.order_type,
                "quantity": intent.quantity,
                "price": intent.price,
                "reason": intent.reason,
                "meta": intent.meta,
            }
        )
    items.sort(key=lambda x: (x["symbol"], x["order_type"], x["price"] or 0))
    return items


class DummyPositionManager:
    def __init__(self, open_positions):
        self._positions = {pos.get("symbol"): pos for pos in open_positions or []}

    def get_open_position(self, symbol: str):
        return self._positions.get(symbol)


def main():
    parser = argparse.ArgumentParser(description="Deterministic replay for TradingEngine.")
    parser.add_argument("--state", required=True, help="Path to JSON state file.")
    parser.add_argument("--policy", required=True, help="Path to JSON policy file.")
    parser.add_argument("--expected", help="Optional path to expected intents JSON.")
    parser.add_argument("--output", help="Optional path to write intents JSON.")
    args = parser.parse_args()

    state = load_json(args.state)
    policy = load_json(args.policy)

    engine = TradingEngine(
        logger=logger,
        position_manager=DummyPositionManager(state.get("open_positions", [])),
    )
    intents = engine.tick(state, policy)
    intents_dict = intents_to_dicts(intents)

    if args.output:
        with open(args.output, "w") as f:
            json.dump(intents_dict, f, indent=2)

    if args.expected:
        expected = load_json(args.expected)
        if expected != intents_dict:
            print("Replay mismatch: intents differ from expected.")
            sys.exit(1)

    print("Replay OK.")


if __name__ == "__main__":
    main()
