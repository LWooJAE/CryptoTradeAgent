from typing import Dict, Any, List
import json
import os

from src.logger import logger as default_logger


class AnomalyDetector:
    def __init__(self, logger=None, app_config=None):
        self.logger = logger if logger else default_logger
        self.app_config = app_config or {}
        self.anomaly_log_file = self.app_config.get("app", {}).get("anomaly_log_file", "anomaly_log.jsonl")

    def detect(self, summary_metrics: Dict[str, Any], strategy_metrics: Dict[str, Any]) -> List[Dict[str, Any]]:
        trading_cfg = self.app_config.get("trading", {})
        max_dd_threshold = trading_cfg.get("anomaly_max_dd_threshold", 0.2)
        order_fail_rate_threshold = trading_cfg.get("anomaly_order_fail_rate_threshold", 0.2)
        win_rate_min = trading_cfg.get("anomaly_win_rate_min", 0.3)
        profit_factor_min = trading_cfg.get("anomaly_profit_factor_min", 1.0)

        anomalies: List[Dict[str, Any]] = []

        max_dd = summary_metrics.get("max_dd", 0.0)
        if max_dd >= max_dd_threshold:
            anomalies.append({"type": "max_drawdown", "value": max_dd, "threshold": max_dd_threshold})

        order_fail_rate = summary_metrics.get("order_fail_rate", 0.0)
        if order_fail_rate >= order_fail_rate_threshold:
            anomalies.append({"type": "order_fail_rate", "value": order_fail_rate, "threshold": order_fail_rate_threshold})

        win_rate = summary_metrics.get("win_rate", 1.0)
        if win_rate < (win_rate_min * 100):
            anomalies.append({"type": "win_rate", "value": win_rate, "threshold": win_rate_min * 100})

        profit_factor = summary_metrics.get("profit_factor", 0.0)
        if profit_factor < profit_factor_min:
            anomalies.append({"type": "profit_factor", "value": profit_factor, "threshold": profit_factor_min})

        if anomalies:
            self._log_anomalies(anomalies, summary_metrics)
        return anomalies

    def _log_anomalies(self, anomalies: List[Dict[str, Any]], summary_metrics: Dict[str, Any]):
        try:
            log_dir = os.path.dirname(self.anomaly_log_file)
            if log_dir:
                os.makedirs(log_dir, exist_ok=True)
            record = {"anomalies": anomalies, "summary_metrics": summary_metrics}
            with open(self.anomaly_log_file, "a") as f:
                f.write(json.dumps(record) + "\n")
        except Exception as e:
            self.logger.warning(f"AnomalyDetector: Failed to write anomaly log: {e}")
