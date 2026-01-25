from dataclasses import dataclass, field
from typing import Any, Dict


@dataclass
class OrderIntent:
    symbol: str
    order_type: str  # e.g., "BUY", "SELL"
    quantity: float
    price: float = None
    reason: str = None
    meta: Dict[str, Any] = field(default_factory=dict)
