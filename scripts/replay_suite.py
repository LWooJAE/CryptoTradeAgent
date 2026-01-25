import json
import sys
from pathlib import Path

root = str(Path(__file__).resolve().parents[1])
if root not in sys.path:
    sys.path.append(root)

from src.engine.trading_engine import TradingEngine
from src.logger import logger


class DummyPositionManager:
    def __init__(self, open_positions):
        self._positions = {pos.get("symbol"): pos for pos in open_positions or []}

    def get_open_position(self, symbol: str):
        return self._positions.get(symbol)


def load_json(path: Path) -> dict:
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


def main():
    fixtures_dir = Path(root) / "tests" / "fixtures" / "replay"
    cases = sorted(fixtures_dir.glob("*_state.json"))
    if not cases:
        print("No replay fixtures found.")
        sys.exit(1)

    failures = 0
    for state_path in cases:
        case_name = state_path.stem.replace("_state", "")
        policy_path = fixtures_dir / f"{case_name}_policy.json"
        expected_path = fixtures_dir / f"{case_name}_expected.json"

        if not policy_path.exists() or not expected_path.exists():
            print(f"[SKIP] {case_name}: missing policy or expected file.")
            continue

        state = load_json(state_path)
        policy = load_json(policy_path)
        expected = load_json(expected_path)

        engine = TradingEngine(
            logger=logger,
            position_manager=DummyPositionManager(state.get("open_positions", [])),
        )
        intents = engine.tick(state, policy)
        intents_dict = intents_to_dicts(intents)

        if intents_dict != expected:
            failures += 1
            print(f"[FAIL] {case_name}")
        else:
            print(f"[OK] {case_name}")

    if failures:
        print(f"Replay suite failed: {failures} case(s).")
        sys.exit(1)

    print("Replay suite OK.")


if __name__ == "__main__":
    main()
