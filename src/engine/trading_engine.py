from typing import List, Dict, Any
from datetime import datetime, timedelta
from src.engine.strategies import STRATEGIES
from src.engine.types import OrderIntent
from src.logger import logger as default_logger # For logging within TradingEngine

class TradingEngine:
    def __init__(self, logger=None, position_manager=None):
        self.logger = logger if logger else default_logger
        self.position_manager = position_manager # Store PositionManager
        self.cooldown_cache: Dict[str, datetime] = {} # Stores symbol -> last intent time
        self.cooldown_duration_seconds = 30 # Default cooldown for a symbol after an intent is generated

    def tick(self, state: dict, policy: dict) -> List[OrderIntent]:
        """
        Processes market state and policy to generate a list of trading intentions.
        This method should be deterministic and not involve LLM calls.
        """
        all_order_intents: List[OrderIntent] = []
        enabled_strategies = policy.get("enabled_strategies", [])
        
        self.logger.info(f"TradingEngine: Running tick for enabled strategies: {enabled_strategies}")

        for strategy_name in enabled_strategies:
            if strategy_name in STRATEGIES:
                strategy_cls = STRATEGIES[strategy_name]
                strategy_instance = strategy_cls() # Instantiate the strategy
                
                # Extract indicators relevant to this strategy (if state.get("indicators") contains per-symbol data)
                # For now, pass all indicators, strategies will filter internally
                symbol_indicators = state.get("indicators", {})

                try:
                    intents_from_strategy = strategy_instance.generate_intents(state, policy, symbol_indicators)
                    self.logger.info(f"Strategy '{strategy_name}' generated {len(intents_from_strategy)} intents.")
                    all_order_intents.extend(intents_from_strategy)
                except Exception as e:
                    self.logger.error(f"Error running strategy '{strategy_name}': {e}", exc_info=True)
            else:
                self.logger.warning(f"TradingEngine: Strategy '{strategy_name}' not found in registry. Skipping.")

        weighted_intents = self._apply_strategy_weighting(all_order_intents, policy)
        final_intents = self._apply_consolidation_rules(weighted_intents, state, policy)

        return final_intents

    def _apply_strategy_weighting(self, intents: List[OrderIntent], policy: Dict[str, Any]) -> List[OrderIntent]:
        if not intents:
            return intents
        weights = policy.get("strategy_weights", {}) if policy else {}
        weighted: List[OrderIntent] = []
        for intent in intents:
            strategy_name = intent.meta.get("strategy_name") if intent.meta else None
            weight = float(weights.get(strategy_name, 1.0))
            confidence = float(intent.meta.get("confidence", 1.0)) if intent.meta else 1.0
            scale = max(0.0, weight * confidence)
            if intent.order_type == "SELL":
                scaled_qty = round(intent.quantity, 6)
            else:
                scaled_qty = round(intent.quantity * scale, 6)
            if scaled_qty <= 0:
                self.logger.info(
                    f"TradingEngine: Dropping intent for {intent.symbol} due to zero weighted quantity."
                )
                continue
            intent.quantity = scaled_qty
            weighted.append(intent)
        return weighted

    def _apply_consolidation_rules(self, intents: List[OrderIntent], state: Dict[str, Any], policy: Dict[str, Any]) -> List[OrderIntent]:
        """
        Applies consolidation rules to a list of OrderIntents to resolve conflicts,
        enforce position limits, and apply cooldowns.
        """
        consolidated_intents: List[OrderIntent] = []
        intents_by_symbol: Dict[str, List[OrderIntent]] = {}

        # Clean up old cooldown entries
        now = datetime.now()
        self.cooldown_cache = {
            symbol: timestamp for symbol, timestamp in self.cooldown_cache.items()
            if (now - timestamp) < timedelta(seconds=self.cooldown_duration_seconds)
        }

        # Group intents by symbol
        for intent in intents:
            if intent.symbol not in intents_by_symbol:
                intents_by_symbol[intent.symbol] = []
            intents_by_symbol[intent.symbol].append(intent)

        for symbol, symbol_intents in intents_by_symbol.items():
            current_open_position = self.position_manager.get_open_position(symbol)
            buy_intents = [i for i in symbol_intents if i.order_type == "BUY"]
            sell_intents = [i for i in symbol_intents if i.order_type == "SELL"]

            # --- Engine-level Cooldown Check ---
            if symbol in self.cooldown_cache and (now - self.cooldown_cache[symbol]) < timedelta(seconds=self.cooldown_duration_seconds):
                self.logger.info(f"Engine: Skipping intents for {symbol} due to cooldown.")
                continue # Skip all intents for this symbol during cooldown

            # --- BUY/SELL Conflict Resolution & New OPEN Restriction ---
            if buy_intents and sell_intents:
                # Conflict: both BUY and SELL for same symbol. Prioritize SELL if position exists.
                if current_open_position:
                    self.logger.warning(f"Engine: Conflicting BUY/SELL intents for {symbol} with open position. Prioritizing SELL.")
                    best_sell = max(sell_intents, key=lambda i: i.meta.get("confidence", 0))
                    consolidated_intents.append(best_sell)
                    self.cooldown_cache[symbol] = now
                else:
                    self.logger.warning(f"Engine: Conflicting BUY/SELL intents for {symbol} without open position. Cancelling both.")
                    # No action, no cooldown update.
            elif buy_intents:
                # Only BUY intents
                if current_open_position:
                    self.logger.info(f"Engine: Rejecting BUY intent for {symbol} as position already open (policy-based restriction).")
                else:
                    if symbol not in self.cooldown_cache:
                        best_buy = max(buy_intents, key=lambda i: i.meta.get("confidence", 0))
                        consolidated_intents.append(best_buy)
                        self.cooldown_cache[symbol] = now
                    else:
                        self.logger.info(f"Engine: Skipping BUY intent for {symbol} due to cooldown.")
            elif sell_intents:
                # Only SELL intents
                best_sell = max(sell_intents, key=lambda i: i.meta.get("confidence", 0))
                consolidated_intents.append(best_sell)
                self.cooldown_cache[symbol] = now

        return consolidated_intents
