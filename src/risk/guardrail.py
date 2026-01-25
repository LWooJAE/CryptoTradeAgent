from typing import List, Tuple
from src.engine.types import OrderIntent
from src.logger import logger as default_logger
from src.config.global_config import get_config
import json
import os

class Guardrail:
    def __init__(self, logger=None, app_config=None):
        self.logger = logger if logger else default_logger
        self.app_config = app_config if app_config else get_config()
        self.halt_file = self.app_config['app'].get('halt_file', 'global_halt_status.json')
        self.drawdown_file = self.app_config['app'].get('drawdown_file', 'drawdown_state.json')
        self._initialize_halt_file()
        self._initialize_drawdown_file()

    def _ensure_parent_dir(self, file_path: str):
        dir_path = os.path.dirname(file_path)
        if dir_path:
            os.makedirs(dir_path, exist_ok=True)

    def _initialize_halt_file(self):
        if not os.path.exists(self.halt_file):
            self._ensure_parent_dir(self.halt_file)
            with open(self.halt_file, 'w', encoding='utf-8') as f:
                json.dump({"halted": False, "reason": "System operational."}, f)
            self.logger.info(f"Guardrail: Initialized GLOBAL_HALT file at {self.halt_file}")

    def _initialize_drawdown_file(self):
        if not os.path.exists(self.drawdown_file):
            self._ensure_parent_dir(self.drawdown_file)
            with open(self.drawdown_file, 'w', encoding='utf-8') as f:
                json.dump({"peak_equity": 0.0}, f)
            self.logger.info(f"Guardrail: Initialized drawdown file at {self.drawdown_file}")

    def _get_global_halt_status(self) -> Tuple[bool, str]:
        if os.path.exists(self.halt_file):
            with open(self.halt_file, 'r', encoding='utf-8-sig') as f:
                status = json.load(f)
                return status.get("halted", False), status.get("reason", "Unknown reason.")
        return False, "Halt file not found, assuming operational."

    def _set_global_halt_status(self, halted: bool, reason: str):
        self._ensure_parent_dir(self.halt_file)
        with open(self.halt_file, 'w', encoding='utf-8') as f:
            json.dump({"halted": halted, "reason": reason}, f)
        self.logger.warning(f"Guardrail: GLOBAL_HALT status set to {halted} with reason: {reason}")

    def _get_peak_equity(self) -> float:
        if not os.path.exists(self.drawdown_file):
            return 0.0
        try:
            with open(self.drawdown_file, 'r', encoding='utf-8-sig') as f:
                data = json.load(f)
                return float(data.get("peak_equity", 0.0))
        except Exception:
            return 0.0

    def _set_peak_equity(self, peak_equity: float):
        self._ensure_parent_dir(self.drawdown_file)
        with open(self.drawdown_file, 'w', encoding='utf-8') as f:
            json.dump({"peak_equity": float(peak_equity)}, f)

    def filter(self, intents: List[OrderIntent], state: dict, policy: dict) -> Tuple[List[OrderIntent], List[OrderIntent]]:
        """
        Filters a list of OrderIntents based on hard risk limits defined in policy.
        Returns a tuple of (approved_intents, rejected_intents).
        """
        approved_intents: List[OrderIntent] = []
        rejected_intents: List[OrderIntent] = []

        self.logger.info("Guardrail: Filtering order intents...")
        halted, halt_reason = self._get_global_halt_status()
        if halted:
            self.logger.warning(
                f"Guardrail: System is in GLOBAL_HALT mode. Reason: {halt_reason}. Rejecting new BUY intents."
            )
            for intent in intents:
                if intent.order_type == "BUY":
                    rejection_reason = (
                        f"System is in GLOBAL_HALT mode: {halt_reason}. Rejecting BUY intent for {intent.symbol}."
                    )
                    self.logger.warning(f"Guardrail rejected BUY intent for {intent.symbol}: {rejection_reason}")
                    rejected_intents.append(intent)
                elif intent.order_type == "SELL":
                    # Allow SELL intents even in HALT mode to close positions and mitigate losses
                    self.logger.info(
                        f"Guardrail allowing SELL intent for {intent.symbol} in HALT mode to close position."
                    )
                    approved_intents.append(intent)
                else:
                    rejection_reason = (
                        f"System is in GLOBAL_HALT mode: {halt_reason}. Rejecting unknown intent type for {intent.symbol}."
                    )
                    self.logger.warning(f"Guardrail rejected {intent.order_type} intent for {intent.symbol}: {rejection_reason}")
                    rejected_intents.append(intent)
            return approved_intents, rejected_intents

        # Get risk parameters from policy and app_config
        max_positions = policy.get("max_positions", 1) # Default to 1 if not set
        daily_loss_limit_percentage = self.app_config['trading']['daily_loss_limit_percentage']
        initial_portfolio_value = self.app_config['trading']['simulated_total_portfolio_value']
        daily_loss_limit = initial_portfolio_value * daily_loss_limit_percentage
        max_total_risk_pct = self.app_config['trading']['max_total_risk_pct']
        max_directional_bias_pct = self.app_config['trading']['max_directional_bias_pct']

        current_open_positions = state.get("open_positions", [])
        current_open_positions_count = len(current_open_positions)
        current_total_pnl = state.get("current_total_pnl", 0) # Assumed to be passed in state
        current_prices = state.get("current_prices", {})
        equity = float(state.get("equity", 0.0))

        # --- Calculate Current Aggregate Risk & Directional Notional ---
        current_aggregate_risk_usd = 0.0
        long_notional_usd = 0.0
        short_notional_usd = 0.0

        for pos in current_open_positions:
            symbol = pos['symbol']
            quantity = pos['quantity']
            entry_price = pos.get('avg_entry_price', current_prices.get(symbol, 0)) # Use avg_entry_price if available
            position_type = pos['position_type']
            current_price = current_prices.get(symbol, 0)
            
            if current_price == 0 or entry_price == 0:
                self.logger.warning(f"Guardrail: Cannot calculate risk for {symbol} due to missing price data.")
                continue

            # Estimate current risk for existing positions (e.g., distance to SL * quantity)
            # This is a simplification; ideally, each position would have its defined stop-loss price
            # For now, let's assume a simplified risk calculation (e.g., 1% of current notional)
            position_notional = quantity * current_price
            current_aggregate_risk_usd += position_notional * 0.01 # Simplified 1% of notional as risk

            if position_type == "LONG":
                long_notional_usd += position_notional
            elif position_type == "SHORT":
                short_notional_usd += position_notional

        total_portfolio_value = initial_portfolio_value + current_total_pnl # Simplified equity

        # --- Hard Limit: Max Drawdown Check ---
        max_drawdown_pct = self.app_config['trading'].get('max_drawdown_pct', 0.0)
        if equity > 0 and max_drawdown_pct > 0:
            peak_equity = self._get_peak_equity()
            if peak_equity <= 0 or equity > peak_equity:
                peak_equity = equity
                self._set_peak_equity(peak_equity)
            drawdown_pct = (peak_equity - equity) / peak_equity if peak_equity > 0 else 0.0
            if drawdown_pct >= max_drawdown_pct:
                halt_reason_trigger = (
                    f"Max drawdown ({max_drawdown_pct*100:.2f}%) exceeded. "
                    f"Peak equity: {peak_equity:.2f}, current equity: {equity:.2f}."
                )
                self.logger.critical(f"Guardrail: TRIGGERING GLOBAL_HALT! {halt_reason_trigger}")
                self._set_global_halt_status(True, halt_reason_trigger)
                return self.filter(intents, state, policy)

        self.logger.debug(f"Guardrail: Current Aggregate Risk: ${current_aggregate_risk_usd:.2f}, Long Notional: ${long_notional_usd:.2f}, Short Notional: ${short_notional_usd:.2f}")
        
        # --- Hard Limit: Daily Loss Limit Check (and Trigger GLOBAL_HALT) ---
        if current_total_pnl < -daily_loss_limit:
            halt_reason_trigger = f"Daily loss limit ({-daily_loss_limit:.2f}) exceeded. Current PnL: {current_total_pnl:.2f}."
            self.logger.critical(f"Guardrail: TRIGGERING GLOBAL_HALT! {halt_reason_trigger}")
            self._set_global_halt_status(True, halt_reason_trigger)
            return self.filter(intents, state, policy) # Recursive call to apply halt logic immediately

        for intent in intents:
            rejection_reason = None
            
            # --- Hard Limit: Max Positions ---
            if intent.order_type == "BUY" and current_open_positions_count >= max_positions:
                rejection_reason = f"Max positions limit ({max_positions}) reached. Cannot open new {intent.symbol} position."
                self.logger.warning(f"Guardrail rejected BUY intent for {intent.symbol}: {rejection_reason}")
                rejected_intents.append(intent)
                continue # Move to next intent

            # --- Aggregate Risk Checks for BUY intents ---
            if intent.order_type == "BUY":
                symbol_current_price = current_prices.get(intent.symbol, 0)
                if symbol_current_price == 0:
                    rejection_reason = f"Current price for {intent.symbol} not available. Cannot evaluate aggregate risk."
                    self.logger.warning(f"Guardrail rejected BUY intent for {intent.symbol}: {rejection_reason}")
                    rejected_intents.append(intent)
                    continue

                # Estimate potential risk for this new BUY intent
                # This needs stop_loss_price from intent.meta
                potential_stop_loss_price = intent.meta.get("stop_loss_price")
                if potential_stop_loss_price is None or potential_stop_loss_price >= symbol_current_price:
                    rejection_reason = f"BUY intent for {intent.symbol} has no valid stop_loss_price for risk calculation."
                    self.logger.warning(f"Guardrail rejected BUY intent for {intent.symbol}: {rejection_reason}")
                    rejected_intents.append(intent)
                    continue

                potential_risk_per_unit = abs(symbol_current_price - potential_stop_loss_price)
                potential_risk_usd = potential_risk_per_unit * intent.quantity
                
                # Check Max Total Risk
                projected_aggregate_risk_usd = current_aggregate_risk_usd + potential_risk_usd
                if projected_aggregate_risk_usd > (total_portfolio_value * max_total_risk_pct):
                    rejection_reason = f"Exceeds max total risk ({max_total_risk_pct*100:.2f}% of equity). Projected: ${projected_aggregate_risk_usd:.2f}, Limit: ${total_portfolio_value * max_total_risk_pct:.2f}."
                    self.logger.warning(f"Guardrail rejected BUY intent for {intent.symbol}: {rejection_reason}")
                    rejected_intents.append(intent)
                    continue

                # Check Max Directional Bias (Long)
                projected_long_notional_usd = long_notional_usd + (intent.quantity * symbol_current_price)
                if projected_long_notional_usd > (total_portfolio_value * max_directional_bias_pct):
                    rejection_reason = f"Exceeds max long directional bias ({max_directional_bias_pct*100:.2f}% of equity). Projected: ${projected_long_notional_usd:.2f}, Limit: ${total_portfolio_value * max_directional_bias_pct:.2f}."
                    self.logger.warning(f"Guardrail rejected BUY intent for {intent.symbol}: {rejection_reason}")
                    rejected_intents.append(intent)
                    continue
            
            # --- SELL intents are generally allowed to reduce risk ---
            # You might add checks here to ensure a valid position exists to SELL, etc.
            # but usually, Guardrail's primary role for SELLs is to ensure they are valid closing orders.
            
            # If no rejection rules triggered, approve the intent
            self.logger.info(f"Guardrail approved {intent.order_type} intent for {intent.symbol}. Reason: {intent.reason}")
            approved_intents.append(intent)

        self.logger.info(f"Guardrail: Approved {len(approved_intents)} intents, Rejected {len(rejected_intents)} intents.")
        return approved_intents, rejected_intents
