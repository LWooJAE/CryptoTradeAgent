from typing import Dict, Type
from src.engine.strategies.base_strategy import BaseStrategy

STRATEGIES: Dict[str, Type[BaseStrategy]] = {}

def register_strategy(strategy_cls: Type[BaseStrategy]):
    """Decorator to register trading strategies."""
    STRATEGIES[strategy_cls.name] = strategy_cls
    return strategy_cls

# Import strategy modules to register them
from . import trend_pullback
from . import range_mean_reversion
from . import vol_breakout
from . import momentum_continuation
from . import vol_breakout_aggressive
from . import momentum_burst
from . import trend_reversal
from . import rotation_universe
