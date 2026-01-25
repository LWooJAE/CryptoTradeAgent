from typing import List, Dict, Any
from src.engine.types import OrderIntent
from src.engine.strategies.base_strategy import BaseStrategy
from src.engine.strategies import register_strategy
from src.logger import logger as default_logger

@register_strategy
class AggressiveVolBreakoutStrategy(BaseStrategy):
    name: str = "AggressiveVolBreakoutStrategy"
    description: str = "Stub strategy (private implementation removed)."

    def __init__(self, logger=None):
        self.logger = logger if logger else default_logger

    def generate_intents(self, state: Dict[str, Any], policy: Dict[str, Any], indicators: Dict[str, Any]) -> List[OrderIntent]:
        self.logger.warning("%s is not available in the public repo.", self.name)
        return []

    def get_required_indicators(self, policy: Dict[str, Any] | None = None) -> Dict[str, Any]:
        return {}
