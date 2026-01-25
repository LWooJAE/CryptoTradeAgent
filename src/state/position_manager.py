from typing import Dict, Any, List, Optional
from datetime import datetime
import json
import os
import uuid

from src.tools.binance_client import BinanceClient
from src.engine.types import OrderIntent
from src.logger import logger as default_logger
from src.config.global_config import get_config
from src.storage.db import Storage

class PositionManager:
    def __init__(self, logger=None, app_config=None, metrics_collector=None):
        self.logger = logger if logger else default_logger
        self.app_config = app_config if app_config else get_config()
        self.binance_client = BinanceClient()
        self.current_positions: Dict[str, Any] = {} # Symbol -> position details
        self.open_orders: List[Dict[str, Any]] = []
        self.trade_log_file = self.app_config['app'].get('trade_log_file', 'trade_log.json') # Purely a log file now
        self.metrics_collector = metrics_collector # Inject MetricsCollector
        self.trade_history_file = self.app_config['app'].get('trade_history_file', 'trade_history.json')
        self.storage = Storage(self.app_config)

        self.current_positions = self.storage.load_positions()
        if self.metrics_collector:
            closed_trades = self.storage.load_closed_trades()
            self.metrics_collector.load_closed_trades(closed_trades)

    def _load_last_trade_snapshot(self) -> Dict[str, Any] | None:
        if not os.path.exists(self.trade_log_file):
            return None
        try:
            with open(self.trade_log_file, "r") as f:
                lines = f.read().splitlines()
            for line in reversed(lines):
                line = line.strip()
                if not line:
                    continue
                event = json.loads(line)
                return event.get("current_positions_snapshot")
        except Exception as e:
            self.logger.warning(f"PositionManager: Failed to read trade log snapshot: {e}")
        return None

    def _save_trade_log(self, trade_entry: Dict[str, Any]):
        """Appends a trade event to the trade log file."""
        log_dir = os.path.dirname(self.trade_log_file)
        if log_dir:
            os.makedirs(log_dir, exist_ok=True)
        mode = 'a' if os.path.exists(self.trade_log_file) else 'w'
        with open(self.trade_log_file, mode) as f:
            if mode == 'a':
                f.write('\n') # Newline for appending
            json.dump(trade_entry, f)
        self.logger.info(f"PositionManager: Logged trade event to {self.trade_log_file}")

    async def fetch_and_reconcile_exchange_state(self):
        """
        Fetches open positions and open orders from the exchange and reconciles with internal state.
        This establishes the exchange as the single source of truth.
        """
        self.logger.info("PositionManager: Fetching and reconciling exchange state...")
        
        # 1. Fetch actual open positions from Binance
        exchange_positions = self.binance_client.get_all_open_positions()
        exchange_symbols = {pos['symbol'] for pos in exchange_positions}
        internal_symbols = set(self.current_positions.keys())
        missing_on_exchange = internal_symbols - exchange_symbols
        new_on_exchange = exchange_symbols - internal_symbols

        if missing_on_exchange:
            self.logger.warning(
                "PositionManager: Internal positions missing on exchange: %s",
                ", ".join(sorted(missing_on_exchange)),
            )
        if new_on_exchange:
            self.logger.info(
                "PositionManager: New exchange positions not in memory: %s",
                ", ".join(sorted(new_on_exchange)),
            )

        stored_positions = self.storage.load_positions()
        self.current_positions = {}
        for pos in exchange_positions:
            symbol = pos.get("symbol")
            stored = stored_positions.get(symbol, {})
            pos["avg_entry_price"] = stored.get("avg_entry_price")
            pos["entry_time"] = stored.get("entry_time")
            pos["target_price"] = stored.get("target_price")
            pos["stop_loss_price"] = stored.get("stop_loss_price")
            pos["strategy_name"] = stored.get("strategy_name")
            self.current_positions[symbol] = pos
        self.logger.info(f"PositionManager: Fetched {len(self.current_positions)} open positions from exchange.")

        # 2. Fetch actual open orders from Binance
        exchange_open_orders = self.binance_client.get_all_open_orders()
        self.open_orders = exchange_open_orders
        self.logger.info(f"PositionManager: Fetched {len(self.open_orders)} open orders from exchange.")

        # Compare last trade snapshot vs exchange for drift visibility
        last_snapshot = self._load_last_trade_snapshot()
        if isinstance(last_snapshot, dict):
            snapshot_symbols = set(last_snapshot.keys())
            missing_vs_snapshot = snapshot_symbols - exchange_symbols
            new_vs_snapshot = exchange_symbols - snapshot_symbols
            if missing_vs_snapshot:
                self.logger.warning(
                    "PositionManager: Snapshot positions missing on exchange: %s",
                    ", ".join(sorted(missing_vs_snapshot)),
                )
            if new_vs_snapshot:
                self.logger.info(
                    "PositionManager: Exchange positions not in last snapshot: %s",
                    ", ".join(sorted(new_vs_snapshot)),
                )

        # TODO: Implement more sophisticated reconciliation logic here
        # For example, compare internal trade_history with exchange positions and orders
        # to identify discrepancies (e.g., missed fills, phantom orders) and resolve them.

        self.logger.info("PositionManager: Exchange state reconciled.")

    def get_open_positions(self) -> List[Dict[str, Any]]:
        """Returns the current in-memory open positions."""
        return list(self.current_positions.values())

    def get_open_position(self, symbol: str) -> Optional[Dict[str, Any]]:
        """Returns details for a specific open position."""
        return self.current_positions.get(symbol)

    def get_open_orders(self) -> List[Dict[str, Any]]:
        """Returns the current in-memory open orders."""
        return self.open_orders

    def update_position_after_order(self, order_info: Dict[str, Any], intent: OrderIntent):
        """
        Updates internal position state after an order is executed.
        This is called by the Executor.
        """
        symbol = order_info['symbol']
        side = order_info['side']
        executed_qty = float(order_info['executedQty'])
        avg_price = float(order_info['avgPrice'])

        self.storage.record_order(order_info, intent.__dict__)
        
        # Log the event to trade_log.json
        trade_event = {
            "timestamp": datetime.utcnow().isoformat(),
            "event_type": "ORDER_EXECUTED",
            "intent": intent.__dict__,
            "order_info": order_info,
            "current_positions_snapshot": self.current_positions.copy() # Snapshot before update
        }
        self._save_trade_log(trade_event)

        # Basic in-memory update (real reconciliation happens on fetch_and_reconcile)
        if side == "BUY":
            # If a BUY order is executed and successfully opens a position
            if symbol not in self.current_positions:
                self.current_positions[symbol] = {
                    "symbol": symbol,
                    "quantity": executed_qty,
                    "avg_entry_price": avg_price,
                    "position_type": "LONG", # Assuming all buys are long
                    "entry_time": order_info.get("orderTime", datetime.utcnow().timestamp() * 1000),
                    "target_price": intent.meta.get("target_price"),
                    "stop_loss_price": intent.meta.get("stop_loss_price"),
                    "strategy_name": intent.meta.get("strategy_name") # Store strategy name
                }
                self.storage.upsert_position(self.current_positions[symbol])
                self.logger.info(f"PositionManager: Opened new position for {symbol}.")
            else:
                # Add to existing position
                pos = self.current_positions[symbol]
                new_total_qty = pos['quantity'] + executed_qty
                pos['avg_entry_price'] = ((pos['avg_entry_price'] * pos['quantity']) + (avg_price * executed_qty)) / new_total_qty
                pos['quantity'] = new_total_qty
                self.storage.upsert_position(pos)
                self.logger.info(f"PositionManager: Added to existing position for {symbol}.")
                
        elif side == "SELL":
            if symbol in self.current_positions:
                pos = self.current_positions[symbol]
                
                # Calculate PnL for the portion being sold
                pnl = (avg_price - pos['avg_entry_price']) * executed_qty
                if pos['position_type'] == "SHORT": # Invert for short positions (if we ever implement them)
                    pnl = -pnl

                if pos['quantity'] <= executed_qty:
                    # Position fully closed
                    closed_trade_details = {
                        "trade_id": intent.meta.get("trade_id", str(uuid.uuid4())), # Use intent's trade_id if available, else new UUID
                        "symbol": symbol,
                        "position_type": pos['position_type'],
                        "status": "CLOSED",
                        "entry_time": pos['entry_time'],
                        "entry_price": pos['avg_entry_price'],
                        "exit_time": datetime.utcnow().isoformat(),
                        "exit_price": avg_price,
                        "quantity": pos['quantity'], # Total quantity of the original position
                        "profit_loss": pnl,
                        "strategy_name": pos.get("strategy_name", "UNKNOWN"),
                        "notes": intent.reason
                    }
                    del self.current_positions[symbol]
                    self.logger.info(f"PositionManager: Position for {symbol} fully closed. PnL: {pnl:.2f}.")
                    if self.metrics_collector:
                        self.metrics_collector.update_metrics(closed_trade_details)
                    self.storage.record_trade(closed_trade_details)
                    self.storage.delete_position(symbol)
                else:
                    # Position partially closed
                    pos['quantity'] -= executed_qty
                    self.storage.upsert_position(pos)
                    self.logger.info(f"PositionManager: Position for {symbol} partially closed.")
            else:
                self.logger.warning(f"PositionManager: Received SELL for {symbol} but no open position found internally.")
        
        self.logger.info(f"PositionManager: Updated internal positions after {side} for {symbol}.")

    def get_pnl_snapshot(self, current_prices: Dict[str, float]) -> Dict[str, float]:
        realized_pnl = self.storage.get_realized_pnl()
        unrealized_pnl = 0.0
        for pos in self.current_positions.values():
            symbol = pos.get("symbol")
            quantity = float(pos.get("quantity", 0.0))
            avg_entry = pos.get("avg_entry_price")
            current_price = current_prices.get(symbol)
            if not symbol or quantity <= 0 or avg_entry is None or current_price is None:
                continue
            if pos.get("position_type", "LONG") == "SHORT":
                pnl = (avg_entry - current_price) * quantity
            else:
                pnl = (current_price - avg_entry) * quantity
            unrealized_pnl += pnl
        return {
            "realized_pnl": realized_pnl,
            "unrealized_pnl": unrealized_pnl,
            "total_pnl": realized_pnl + unrealized_pnl,
        }
