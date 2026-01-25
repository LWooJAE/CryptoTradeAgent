from typing import Dict, Any
from src.logger import logger as default_logger

class PositionSizer:
    def __init__(self, logger=None):
        self.logger = logger if logger else default_logger

    def get_position_size(
        self,
        equity: float,
        stop_loss_price: float,
        entry_price: float,
        strategy_risk_pct: float,
        risk_mode_multiplier: float,
        max_notional_pct_of_equity: float,
        symbol_precision: int = 6 # How many decimal places for the quantity
    ) -> float:
        """
        Calculates the quantity for an order based on risk-based position sizing.

        Args:
            equity (float): Current account equity.
            stop_loss_price (float): The price at which the stop-loss order would trigger.
            entry_price (float): The price at which the order is intended to be executed.
            strategy_risk_pct (float): The percentage of equity to risk per trade (e.g., 0.01 for 1%).
            risk_mode_multiplier (float): Multiplier based on current risk mode (e.g., 0.5 for conservative, 1.0 for normal).
            max_notional_pct_of_equity (float): Maximum percentage of equity to allocate to a single position's notional value.
            symbol_precision (int): Number of decimal places for the symbol's quantity.

        Returns:
            float: The calculated quantity for the order. Returns 0 if calculation results in invalid quantity.
        """
        if equity <= 0 or entry_price <= 0 or stop_loss_price <= 0 or strategy_risk_pct <= 0 or risk_mode_multiplier <= 0:
            self.logger.warning("PositionSizer: Invalid input parameters for position sizing. Returning 0 quantity.")
            return 0.0

        # Calculate the percentage risk per share/coin
        stop_loss_pct = abs((entry_price - stop_loss_price) / entry_price)
        
        if stop_loss_pct <= 0:
            self.logger.warning("PositionSizer: Stop loss percentage is zero or negative, cannot calculate risk. Returning 0 quantity.")
            return 0.0

        # Calculate the dollar amount to risk for this trade
        risk_amount = equity * strategy_risk_pct * risk_mode_multiplier
        
        # Calculate the notional value of the position
        # position_notional = risk_amount / stop_loss_pct if stop_loss_pct > 0 else float('inf')
        
        # Calculate the quantity based on the risk amount
        # Quantity = Risk Amount / (Entry Price * Stop Loss Percentage)
        # However, it's more direct to say:
        # Quantity = Risk Amount / (absolute difference between entry and stop loss price)
        quantity_from_risk = risk_amount / abs(entry_price - stop_loss_price) if abs(entry_price - stop_loss_price) > 0 else 0.0

        # Apply maximum notional value constraint
        max_notional_value = equity * max_notional_pct_of_equity
        max_quantity_from_notional = max_notional_value / entry_price if entry_price > 0 else 0.0

        # Take the minimum of the two quantities
        final_quantity = min(quantity_from_risk, max_quantity_from_notional)
        
        # Round to appropriate symbol precision
        return round(final_quantity, symbol_precision)
