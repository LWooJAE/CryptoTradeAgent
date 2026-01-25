import hashlib
import os
from typing import List, Dict, Any
from src.engine.types import OrderIntent
from src.tools.binance_client import BinanceClient
from datetime import datetime, timedelta
from src.logger import logger as default_logger
from src.config.global_config import get_config
import json

class Executor:
    def __init__(self, logger=None, current_mode: str = "research", app_config=None, position_manager=None):
        self.logger = logger if logger else default_logger
        self.current_mode = current_mode
        self.app_config = app_config if app_config else get_config()
        self.binance_client = BinanceClient()
        self.client_order_id_cache: Dict[str, datetime] = {} # Stores clientOrderId -> timestamp
        self.cache_duration_minutes = 5 # Cache entries valid for 5 minutes
        self.position_manager = position_manager # Inject PositionManager
        self.halt_file = self.app_config['app'].get('halt_file', 'global_halt_status.json')
        self.order_fail_window_minutes = self.app_config['trading'].get('order_fail_window_minutes', 5)
        self.order_fail_max_per_window = self.app_config['trading'].get('order_fail_max_per_window', 3)
        self.failure_timestamps: List[datetime] = []

    def _build_intent_key(self, intent: OrderIntent) -> str:
        meta_json = json.dumps(intent.meta, sort_keys=True)
        return f"{intent.symbol}|{intent.order_type}|{intent.quantity}|{intent.price}|{intent.reason}|{meta_json}"

    def _generate_client_order_id(self, intent_key: str) -> str:
        """Generates a consistent clientOrderId for idempotency."""
        return hashlib.sha256(intent_key.encode()).hexdigest()[:32]

    def _record_order_failure(self, reason: str):
        now = datetime.now()
        self.failure_timestamps.append(now)
        self.failure_timestamps = [
            ts for ts in self.failure_timestamps
            if (now - ts) < timedelta(minutes=self.order_fail_window_minutes)
        ]
        if len(self.failure_timestamps) >= self.order_fail_max_per_window:
            halt_reason = (
                f"Order failure threshold exceeded: {len(self.failure_timestamps)} "
                f"within {self.order_fail_window_minutes} minutes. Last error: {reason}"
            )
            halt_dir = os.path.dirname(self.halt_file)
            if halt_dir:
                os.makedirs(halt_dir, exist_ok=True)
            with open(self.halt_file, 'w', encoding='utf-8') as f:
                json.dump({"halted": True, "reason": halt_reason}, f)
            self.logger.critical(f"Executor: GLOBAL_HALT set due to order failures. {halt_reason}")

    def _try_reconcile_order(self, intent: OrderIntent, client_order_id: str) -> Dict[str, Any] | None:
        try:
            order = self.binance_client.get_order_by_client_id(intent.symbol, client_order_id)
        except Exception as e:
            self.logger.error(
                f"Executor: Failed to reconcile order {client_order_id} for {intent.symbol}: {e}",
                exc_info=True,
            )
            return None

        if order and order.get("status") in ["FILLED", "PARTIALLY_FILLED"]:
            self.logger.info(
                f"Executor: Reconciled order {order.get('orderId')} ({client_order_id}) "
                f"for {intent.symbol} {intent.order_type} after failure."
            )
            return order
        return None

    def execute(self, approved_intents: List[OrderIntent]):
        """
        Executes a list of approved OrderIntents.
        This involves interacting with the BinanceClient to place actual orders.
        """
        self.logger.info(f"Executor: Attempting to execute {len(approved_intents)} approved intents...")

        # Clean up old entries in cache
        now = datetime.now()
        self.client_order_id_cache = {
            id_key: timestamp for id_key, timestamp in self.client_order_id_cache.items()
            if (now - timestamp) < timedelta(minutes=self.cache_duration_minutes)
        }

        for intent in approved_intents:
            intent_key = self._build_intent_key(intent)
            client_order_id = self._generate_client_order_id(intent_key)

            # Check for duplicate intent in cache
            if client_order_id in self.client_order_id_cache:
                self.logger.warning(
                    f"Executor: Detected duplicate intent {client_order_id} for {intent.symbol} {intent.order_type}. "
                    "Skipping order to prevent double execution."
                )
                continue # Skip this intent to prevent duplicate order

            try:
                self.logger.info(f"Executor: Processing OrderIntent: {intent.order_type} {intent.quantity} {intent.symbol} (Reason: {intent.reason})")
                if self.binance_client.mode == "paper" and intent.price:
                    self.binance_client.price_cache[intent.symbol] = float(intent.price)
                
                # Call BinanceClient to create the market order
                order_result = self.binance_client.create_market_order(
                    symbol=intent.symbol,
                    side=intent.order_type,
                    quantity=intent.quantity,
                    clientOrderId=client_order_id
                )

                if order_result and order_result.get("status") in ["FILLED", "PARTIALLY_FILLED"]:
                    self.logger.info(
                        f"Order {order_result.get('orderId')} ({client_order_id}) for {intent.symbol} "
                        f"{intent.order_type} {order_result.get('executedQty')} executed successfully."
                    )
                    
                    # Add to cache upon successful submission
                    self.client_order_id_cache[client_order_id] = now

                    # TODO: Implement "order inquiry confirmation" flow here:
                    # If create_market_order fails or times out, query Binance using clientOrderId
                    # to confirm the order status and reconcile.
                    # This is crucial to avoid assuming failure when an order actually went through.

                    # Delegate position update and trade logging to PositionManager
                    self.position_manager.update_position_after_order(order_result, intent)
                    
                    self.logger.info(f"Executor: Order executed. PositionManager updated.")

                else:
                    failure_reason = f"Order for {intent.symbol} {intent.order_type} failed: {order_result}"
                    self.logger.error(failure_reason)
                    reconciled = self._try_reconcile_order(intent, client_order_id)
                    if reconciled:
                        self.client_order_id_cache[client_order_id] = now
                        self.position_manager.update_position_after_order(reconciled, intent)
                        continue
                    self._record_order_failure(failure_reason)

            except Exception as e: # Catch all exceptions including RetryError which is re-raised
                failure_reason = f"Error executing intent for {intent.symbol} {intent.order_type}: {e}"
                self.logger.error(failure_reason, exc_info=True)
                reconciled = self._try_reconcile_order(intent, client_order_id)
                if reconciled:
                    self.client_order_id_cache[client_order_id] = now
                    self.position_manager.update_position_after_order(reconciled, intent)
                    continue
                self._record_order_failure(failure_reason)

        self.logger.info("Executor: Finished processing approved intents.")
