from typing import Dict, Any, List
from dataclasses import dataclass, field
import json
import os
from datetime import datetime, timedelta
from src.logger import logger as default_logger
from src.config.global_config import get_config
from src.engine.strategies import STRATEGIES

@dataclass
class PolicyChange:
    enabled_strategies: List[str] = field(default_factory=list)
    param_overrides: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    max_positions: int = 0
    risk_mode: str = "normal" # conservative, normal, aggressive
    strategy_risk_pct: Dict[str, float] = field(default_factory=dict)

class PolicyManager:
    def __init__(self, logger=None, app_config=None):
        self.logger = logger if logger else default_logger
        self.app_config = app_config if app_config else get_config()
        self.policy_file = self.app_config['app'].get('policy_file', 'policy.json') # Default policy.json
        self.current_policy = self._load_from_file()
        self.previous_policy = self.current_policy.copy() # Initialize previous_policy for rollback
        self.last_policy_change_time = datetime.min # Track last change for cooldown
        self.changes_today = 0 # Track daily changes

    def _load_from_file(self) -> Dict[str, Any]:
        """Loads policy from file or returns default."""
        if os.path.exists(self.policy_file):
            with open(self.policy_file, "r") as f:
                try:
                    policy = json.load(f)
                    self.logger.info(f"PolicyManager: Loaded policy from {self.policy_file}")
                    return policy
                except json.JSONDecodeError:
                    self.logger.error(f"PolicyManager: Error decoding policy from {self.policy_file}. Using default.")
        
        self.logger.info("PolicyManager: Using default policy.")
        return {
            "enabled_strategies": [
                "AggressiveVolBreakoutStrategy",
                "MomentumBurstStrategy",
                "TrendPullbackStrategy",
            ],
            "param_overrides": {
                "AggressiveVolBreakoutStrategy": {"quantity": 0.001},
                "MomentumBurstStrategy": {"quantity": 0.001},
                "TrendPullbackStrategy": {"quantity": 0.001},
            },
            "max_positions": 1,
            "risk_mode": "normal",
            "strategy_weights": {
                "AggressiveVolBreakoutStrategy": 0.6,
                "MomentumBurstStrategy": 0.25,
                "TrendPullbackStrategy": 0.15,
            },
            "strategy_risk_pct": { # Default risk % per strategy
                "TrendPullbackStrategy": 0.01, # 1% risk
                "AggressiveVolBreakoutStrategy": 0.02,
                "MomentumBurstStrategy": 0.015,
                "RangeMeanReversionStrategy": 0.005, # 0.5% risk
                "VolBreakoutStrategy": 0.02, # 2% risk
                "MomentumContinuationStrategy": 0.01,
                "TrendReversalStrategy": 0.002, # Lower risk for contrarian
                "RotationUniverseStrategy": 0.008,
            }
        }

    def _save_to_file(self):
        """Saves the current policy to file."""
        dir_path = os.path.dirname(self.policy_file)
        if dir_path:
            os.makedirs(dir_path, exist_ok=True)
        with open(self.policy_file, "w") as f:
            json.dump(self.current_policy, f, indent=4)
        self.logger.info(f"PolicyManager: Saved current policy to {self.policy_file}")

    def load(self) -> Dict[str, Any]:
        """
        Returns the current trading policy.
        """
        return self.current_policy

    def apply_policy_change(self, proposed_policy: Dict[str, Any]):
        """
        Applies proposed policy changes after validation and clamping.
        """
        self.logger.info(f"PolicyManager: Proposed policy change received: {proposed_policy}")

        has_enabled_strategies = "enabled_strategies" in proposed_policy
        has_param_overrides = "param_overrides" in proposed_policy
        has_max_positions = "max_positions" in proposed_policy
        has_risk_mode = "risk_mode" in proposed_policy
        has_strategy_risk_pct = "strategy_risk_pct" in proposed_policy
        has_strategy_weights = "strategy_weights" in proposed_policy

        # Convert proposed_policy (dict) to PolicyChange dataclass for easier validation
        try:
            # First, check for 'status' == 'no_change' from LLM
            if proposed_policy.get("status") == "no_change":
                self.logger.info(f"PolicyManager: LLM proposed no change. Reason: {proposed_policy.get('reason', 'N/A')}")
                return # No action needed

            policy_change_obj = PolicyChange(**proposed_policy)
        except TypeError as e:
            self.logger.error(f"PolicyManager: Invalid policy change format: {e}. Proposed: {proposed_policy}")
            return

        # --- Validation Checks ---
        now = datetime.now()
        
        # 1. Minimum Hold Time
        min_hold_time_minutes = self.app_config['trading']['policy_change_min_hold_time_minutes']
        if (now - self.last_policy_change_time) < timedelta(minutes=min_hold_time_minutes):
            self.logger.warning(
                f"Policy change rejected: Minimum hold time ({min_hold_time_minutes} min) not met. "
                f"Last change at {self.last_policy_change_time.strftime('%H:%M')}."
            )
            return

        # 2. Max Changes Per Day
        max_changes_per_day = self.app_config['trading']['policy_change_max_changes_per_day']
        if self.last_policy_change_time.date() != now.date():
            self.changes_today = 0 # Reset daily count
        if self.changes_today >= max_changes_per_day:
            self.logger.warning(
                f"Policy change rejected: Max changes per day ({max_changes_per_day}) exceeded."
            )
            return

        # --- Clamping Parameters ---
        clamping_limits = self.app_config['trading']['policy_change_param_range_limit']

        # Validate risk_mode
        if policy_change_obj.risk_mode not in ["conservative", "normal", "aggressive"]:
            self.logger.warning(f"PolicyManager: Invalid risk_mode '{policy_change_obj.risk_mode}', defaulting to 'normal'.")
            policy_change_obj.risk_mode = "normal"

        # Filter enabled strategies to known list
        if has_enabled_strategies:
            valid_strategies = [s for s in policy_change_obj.enabled_strategies if s in STRATEGIES]
            if not valid_strategies:
                self.logger.warning("Policy change rejected: No valid enabled_strategies after validation.")
                return
            policy_change_obj.enabled_strategies = valid_strategies
        
        # Clamp max_positions
        if has_max_positions:
            limits = clamping_limits.get("max_positions")
            if limits:
                current_max_positions = self.current_policy.get("max_positions", 0)
                min_val = int(current_max_positions * limits["min"])
                max_val = int(current_max_positions * limits["max"])
                policy_change_obj.max_positions = max(1, max(min_val, min(max_val, policy_change_obj.max_positions)))
                if policy_change_obj.max_positions != proposed_policy["max_positions"]:
                    self.logger.info(
                        f"Clamped max_positions from {proposed_policy['max_positions']} to {policy_change_obj.max_positions}"
                    )
        
        # Clamp strategy_risk_pct values
        if has_strategy_risk_pct:
            for strategy, risk_pct in proposed_policy["strategy_risk_pct"].items():
                limits = clamping_limits.get("strategy_risk_pct_range") # A generic range for all strategy_risk_pct
                if limits:
                    # Current strategy risk pct (if it exists)
                    current_risk_pct = self.current_policy.get("strategy_risk_pct", {}).get(strategy, 0.01) # Default to 1%
                    min_val = current_risk_pct * limits["min"]
                    max_val = current_risk_pct * limits["max"]
                    
                    clamped_risk_pct = max(min_val, min(max_val, risk_pct))
                    policy_change_obj.strategy_risk_pct[strategy] = clamped_risk_pct

                    if clamped_risk_pct != risk_pct:
                        self.logger.info(
                            f"Clamped strategy_risk_pct for {strategy} from {risk_pct} to {clamped_risk_pct}"
                        )

        # Clamp per-strategy quantity overrides if present
        if has_param_overrides:
            quantity_limits = clamping_limits.get("quantity")
            if quantity_limits:
                for strategy, params in proposed_policy["param_overrides"].items():
                    if strategy not in STRATEGIES:
                        continue
                    if "quantity" in params:
                        current_qty = self.current_policy.get("param_overrides", {}).get(strategy, {}).get("quantity", 0.001)
                        min_val = current_qty * quantity_limits["min"]
                        max_val = current_qty * quantity_limits["max"]
                        clamped_qty = max(min_val, min(max_val, params["quantity"]))
                        policy_change_obj.param_overrides.setdefault(strategy, {})["quantity"] = clamped_qty
                        if clamped_qty != params["quantity"]:
                            self.logger.info(
                                f"Clamped quantity for {strategy} from {params['quantity']} to {clamped_qty}"
                            )
        # --- Apply Change ---
        # Create a new policy dict from the validated/clamped PolicyChange object
        new_policy = json.loads(json.dumps(self.current_policy))
        if has_enabled_strategies:
            new_policy["enabled_strategies"] = policy_change_obj.enabled_strategies
        if has_param_overrides:
            unknown_overrides = [k for k in proposed_policy.get("param_overrides", {}) if k not in STRATEGIES]
            if unknown_overrides:
                self.logger.warning(
                    "PolicyManager: param_overrides include unknown strategies (kept as-is): %s",
                    ", ".join(sorted(unknown_overrides)),
                )
            merged_overrides = new_policy.get("param_overrides", {})
            for strategy, params in policy_change_obj.param_overrides.items():
                merged_params = merged_overrides.get(strategy, {})
                merged_params.update(params)
                merged_overrides[strategy] = merged_params
            for strategy, params in proposed_policy.get("param_overrides", {}).items():
                if strategy in policy_change_obj.param_overrides:
                    continue
                existing = merged_overrides.get(strategy, {})
                if isinstance(existing, dict) and isinstance(params, dict):
                    existing.update(params)
                    merged_overrides[strategy] = existing
                else:
                    merged_overrides[strategy] = params
            new_policy["param_overrides"] = merged_overrides
        if has_max_positions:
            new_policy["max_positions"] = policy_change_obj.max_positions
        if has_risk_mode:
            new_policy["risk_mode"] = policy_change_obj.risk_mode
        if has_strategy_risk_pct:
            merged_risk = new_policy.get("strategy_risk_pct", {})
            merged_risk.update(policy_change_obj.strategy_risk_pct)
            new_policy["strategy_risk_pct"] = merged_risk
        if has_strategy_weights:
            valid_weights = {
                k: float(v)
                for k, v in proposed_policy.get("strategy_weights", {}).items()
                if k in STRATEGIES
            }
            new_policy["strategy_weights"] = valid_weights

        # For rollback: store previous policy
        self.previous_policy = json.loads(json.dumps(self.current_policy))
        
        self.current_policy = new_policy
        self._save_to_file()
        
        self.last_policy_change_time = now
        self.changes_today += 1
        self.logger.info("Policy change applied successfully.")
        self.logger.info(f"New current policy: {self.current_policy}")

    def apply_risk_mode(self, risk_mode: str, force: bool = False):
        """
        Updates only the risk_mode while preserving the rest of the policy.
        """
        if risk_mode not in ["conservative", "normal", "aggressive"]:
            self.logger.warning(f"PolicyManager: Invalid risk_mode '{risk_mode}', defaulting to 'normal'.")
            risk_mode = "normal"

        now = datetime.now()
        if not force:
            min_hold_time_minutes = self.app_config['trading']['policy_change_min_hold_time_minutes']
            if (now - self.last_policy_change_time) < timedelta(minutes=min_hold_time_minutes):
                self.logger.warning(
                    f"Risk mode change rejected: Minimum hold time ({min_hold_time_minutes} min) not met."
                )
                return

            max_changes_per_day = self.app_config['trading']['policy_change_max_changes_per_day']
            if self.last_policy_change_time.date() != now.date():
                self.changes_today = 0
            if self.changes_today >= max_changes_per_day:
                self.logger.warning(
                    f"Risk mode change rejected: Max changes per day ({max_changes_per_day}) exceeded."
                )
                return

        updated_policy = self.current_policy.copy()
        updated_policy["risk_mode"] = risk_mode
        self.previous_policy = self.current_policy.copy()
        self.current_policy = updated_policy
        self._save_to_file()
        self.last_policy_change_time = now
        self.changes_today += 1
        self.logger.info(f"Risk mode updated to {risk_mode}.")
