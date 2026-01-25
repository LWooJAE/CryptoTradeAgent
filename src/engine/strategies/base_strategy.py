from abc import ABC, abstractmethod
from typing import List, Dict, Any

from src.risk.position_sizer import PositionSizer

from src.engine.types import OrderIntent

class BaseStrategy(ABC):
    """
    Base class for all trading strategies.
    Defines the interface for generating order intents and declaring required indicators.
    """
    name: str = "BaseStrategy"
    description: str = "A base trading strategy."

    @abstractmethod
    def generate_intents(self, state: Dict[str, Any], policy: Dict[str, Any], indicators: Dict[str, Any]) -> List[OrderIntent]:
        """
        Generates a list of OrderIntents based on the current market state, policy, and indicators.
        This method must be deterministic and must not involve any LLM calls.
        """
        pass

    @abstractmethod
    def get_required_indicators(self, policy: Dict[str, Any] | None = None) -> Dict[str, Any]:
        """
        Returns a dictionary declaring the technical indicators and their parameters
        required by this strategy.
        Example: {"BTCUSDT": {"interval": "1m", "indicators": ["rsi", "macd"]}}
        """
        pass

    def _get_symbols(self, policy: Dict[str, Any] | None) -> List[str]:
        if not policy:
            return ["BTCUSDT"]
        strategy_params = policy.get("param_overrides", {}).get(self.name, {})
        symbols = strategy_params.get("symbols", ["BTCUSDT"])
        if isinstance(symbols, str):
            return [symbols]
        return list(symbols)

    def _get_quantity(self, policy: Dict[str, Any] | None, default_qty: float) -> float:
        if not policy:
            return default_qty
        strategy_params = policy.get("param_overrides", {}).get(self.name, {})
        return float(strategy_params.get("quantity", default_qty))

    def _get_risk_mode_multiplier(self, policy: Dict[str, Any] | None) -> float:
        mode = "normal"
        if policy:
            mode = policy.get("risk_mode", "normal")
        return {"conservative": 0.5, "normal": 1.0, "aggressive": 1.5}.get(mode, 1.0)

    def _get_strategy_risk_pct(self, policy: Dict[str, Any] | None, default_pct: float = 0.01) -> float:
        if not policy:
            return default_pct
        return float(policy.get("strategy_risk_pct", {}).get(self.name, default_pct))

    def _size_quantity(
        self,
        state: Dict[str, Any],
        policy: Dict[str, Any],
        entry_price: float,
        stop_loss_price: float,
        default_qty: float,
    ) -> float:
        equity = float(state.get("equity", 0))
        max_notional_pct = float(state.get("max_position_percentage", 0))
        if equity <= 0 or max_notional_pct <= 0 or entry_price <= 0 or stop_loss_price <= 0:
            return self._get_quantity(policy, default_qty)

        strategy_risk_pct = self._get_strategy_risk_pct(policy)
        risk_mode_multiplier = self._get_risk_mode_multiplier(policy)
        sizer = PositionSizer(logger=getattr(self, "logger", None))
        qty = sizer.get_position_size(
            equity=equity,
            stop_loss_price=stop_loss_price,
            entry_price=entry_price,
            strategy_risk_pct=strategy_risk_pct,
            risk_mode_multiplier=risk_mode_multiplier,
            max_notional_pct_of_equity=max_notional_pct,
        )
        if qty <= 0:
            return self._get_quantity(policy, default_qty)
        return qty

    def _get_symbol_indicators(
        self,
        indicators: Dict[str, Any],
        symbol: str,
        interval: str | None = None,
    ) -> Dict[str, Any]:
        """
        Returns indicator values for a symbol and optional interval.
        Supports both legacy {symbol: indicators} and nested {symbol: {interval: indicators}} shapes.
        """
        if not indicators or not symbol:
            return {}
        symbol_data = indicators.get(symbol, {})
        if not isinstance(symbol_data, dict):
            return {}
        if interval and isinstance(symbol_data.get(interval), dict):
            return symbol_data[interval]
        if interval:
            logger = getattr(self, "logger", None)
            if logger:
                logger.warning(
                    "%s: indicators for %s at interval %s not found; skipping.",
                    self.name,
                    symbol,
                    interval,
                )
            return {}
        if any(not isinstance(v, dict) for v in symbol_data.values()):
            return symbol_data
        for value in symbol_data.values():
            if isinstance(value, dict):
                return value
        return {}
