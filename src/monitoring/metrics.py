from typing import Dict, Any, List
from datetime import datetime
import json
import os

class MetricsCollector:
    def __init__(self, logger=None, app_config=None, position_manager=None):
        self.logger = logger
        self.app_config = app_config or {}
        self.position_manager = position_manager
        
        self.closed_trades: List[Dict[str, Any]] = [] # Stores closed trades for metric calculation
        self.strategy_metrics: Dict[str, Dict[str, Any]] = {} # Aggregated metrics per strategy
        self.summary_metrics: Dict[str, Any] = self._empty_summary()
        self.metrics_log_file = self.app_config.get("app", {}).get("metrics_log_file", "metrics.jsonl")
        self.starting_equity = self.app_config.get("trading", {}).get("simulated_total_portfolio_value", 0.0)
        self.execution_stats: Dict[str, Any] = {}

    def update_metrics(self, trade: Dict[str, Any]):
        """
        Updates internal metrics when a trade is closed.
        """
        self.closed_trades.append(trade)
        self._recalculate_metrics()
        self._append_metrics_snapshot()
        self.logger.info(f"MetricsCollector: Updated metrics after closing trade {trade.get('trade_id')}.")

    def load_closed_trades(self, trades: List[Dict[str, Any]]):
        if not trades:
            return
        self.closed_trades = list(trades)
        self._recalculate_metrics()

    def _recalculate_metrics(self):
        """
        Recalculates all relevant metrics based on closed trades.
        This can be optimized to only recalculate changed parts.
        """
        if not self.closed_trades:
            return

        # Overall Metrics
        total_pnl = sum(t.get("profit_loss", 0.0) for t in self.closed_trades)
        winning_trades = [t for t in self.closed_trades if t.get("profit_loss", 0.0) > 0]
        losing_trades = [t for t in self.closed_trades if t.get("profit_loss", 0.0) <= 0]
        
        total_trades = len(self.closed_trades)
        win_rate = (len(winning_trades) / total_trades) * 100 if total_trades > 0 else 0
        avg_pnl = total_pnl / total_trades if total_trades > 0 else 0
        
        total_wins = sum(t.get("profit_loss", 0.0) for t in winning_trades)
        total_losses = sum(t.get("profit_loss", 0.0) for t in losing_trades)
        profit_factor = abs(total_wins / total_losses) if total_losses != 0 else (100 if total_wins > 0 else 0)

        # Max Drawdown based on cumulative PnL curve
        equity = self.starting_equity
        peak = equity
        max_dd = 0.0
        for trade in self.closed_trades:
            equity += trade.get("profit_loss", 0.0)
            if equity > peak:
                peak = equity
            if peak > 0:
                dd = (peak - equity) / peak
                if dd > max_dd:
                    max_dd = dd

        slippage_avg = self.execution_stats.get("slippage_avg", 0.0)
        fill_rate = self.execution_stats.get("fill_rate", 1.0)
        order_fail_rate = self.execution_stats.get("order_fail_rate", 0.0)

        self.summary_metrics = {
            "total_trades": total_trades,
            "total_pnl": total_pnl,
            "win_rate": win_rate,
            "avg_pnl": avg_pnl,
            "profit_factor": profit_factor,
            "max_dd": max_dd,
            "slippage_avg": slippage_avg,
            "fill_rate": fill_rate,
            "order_fail_rate": order_fail_rate,
            "timestamp": datetime.utcnow().isoformat()
        }

        # Strategy-specific Metrics
        for trade in self.closed_trades:
            strategy_name = trade.get("strategy_name", "UNKNOWN") # Assume strategy name is logged in trade meta
            if strategy_name not in self.strategy_metrics:
                self.strategy_metrics[strategy_name] = {
                    "closed_trades": [],
                    "total_pnl": 0.0,
                    "winning_trades": [],
                    "losing_trades": [],
                }
            
            self.strategy_metrics[strategy_name]["closed_trades"].append(trade)
            self.strategy_metrics[strategy_name]["total_pnl"] += trade.get("profit_loss", 0.0)
            if trade.get("profit_loss", 0.0) > 0:
                self.strategy_metrics[strategy_name]["winning_trades"].append(trade)
            else:
                self.strategy_metrics[strategy_name]["losing_trades"].append(trade)
            
            # Recalculate summary metrics for each strategy
            strat_total_trades = len(self.strategy_metrics[strategy_name]["closed_trades"])
            strat_win_rate = (len(self.strategy_metrics[strategy_name]["winning_trades"]) / strat_total_trades) * 100 if strat_total_trades > 0 else 0
            strat_avg_pnl = self.strategy_metrics[strategy_name]["total_pnl"] / strat_total_trades if strat_total_trades > 0 else 0
            
            strat_total_wins = sum(t.get("profit_loss", 0.0) for t in self.strategy_metrics[strategy_name]["winning_trades"])
            strat_total_losses = sum(t.get("profit_loss", 0.0) for t in self.strategy_metrics[strategy_name]["losing_trades"])
            strat_profit_factor = abs(strat_total_wins / strat_total_losses) if strat_total_losses != 0 else (100 if strat_total_wins > 0 else 0)

            self.strategy_metrics[strategy_name].update({
                "total_trades": strat_total_trades,
                "win_rate": strat_win_rate,
                "avg_pnl": strat_avg_pnl,
                "profit_factor": strat_profit_factor,
                "timestamp": datetime.utcnow().isoformat()
            })

    def _append_metrics_snapshot(self):
        try:
            log_dir = os.path.dirname(self.metrics_log_file)
            if log_dir:
                os.makedirs(log_dir, exist_ok=True)
            with open(self.metrics_log_file, "a") as f:
                f.write(json.dumps(self.summary_metrics) + "\n")
        except Exception as e:
            if self.logger:
                self.logger.warning(f"MetricsCollector: Failed to write metrics snapshot: {e}")

    def _empty_summary(self) -> Dict[str, Any]:
        return {
            "total_trades": 0,
            "total_pnl": 0.0,
            "win_rate": 0.0,
            "avg_pnl": 0.0,
            "profit_factor": 0.0,
            "max_dd": 0.0,
            "slippage_avg": 0.0,
            "fill_rate": 1.0,
            "order_fail_rate": 0.0,
            "timestamp": datetime.utcnow().isoformat()
        }

    def update_execution_stats(self, stats: Dict[str, Any]):
        self.execution_stats.update(stats or {})

    def get_summary_metrics(self) -> Dict[str, Any]:
        """
        Returns overall summary metrics.
        """
        return self.summary_metrics if self.summary_metrics else self._empty_summary()

    def get_strategy_metrics(self) -> Dict[str, Dict[str, Any]]:
        """
        Returns aggregated metrics for each strategy.
        """
        return {name: {k:v for k,v in metrics.items() if k not in ["closed_trades", "winning_trades", "losing_trades"]} for name, metrics in self.strategy_metrics.items()}
