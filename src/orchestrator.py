import asyncio
import json
import re
import os
from datetime import datetime, timedelta
from typing import Any, Dict, List

from src.agent import create_agent
from src.config.agent_config import load_agent_config
from src.engine.trading_engine import TradingEngine
from src.engine.types import OrderIntent
from src.risk.guardrail import Guardrail
from src.policy.policy_manager import PolicyManager
from src.execution.executor import Executor
from src.state.position_manager import PositionManager # Import PositionManager
from src.engine.strategies import STRATEGIES # Import STRATEGIES registry
from src.monitoring.metrics import MetricsCollector
from src.monitoring.anomaly import AnomalyDetector

class AgentOrchestrator:
    """
    The core orchestrator for the trading agent system.
    This class is designed to be reusable for both Streamlit (UI) and Headless (CLI) modes.
    """
    def __init__(self, global_config, logger, stop_event, current_mode: str):
        self.app_config = global_config
        self.trading_config = global_config['trading']
        self.logger = logger  # Accepts any logger-like object (standard logger, queue logger, etc.)
        self.stop_event = stop_event
        self.current_mode = current_mode # Store the current mode string
        self.agent_config = load_agent_config()
        allowlists = self.agent_config.get("mode_tool_allowlists") or global_config.get("mode_tool_allowlists", {})
        self.mode_tool_allowlists = allowlists if isinstance(allowlists, dict) else {}

        self.voting_orchestrator = None
        self.market_condition_agent = None
        self.volatility_screener_agent = None
        self.journaling_agent = None
        self.risk_monitor_agent = None
        
        self.initial_portfolio_value = self.trading_config['simulated_total_portfolio_value']
        self.daily_loss_limit = self.initial_portfolio_value * self.trading_config['daily_loss_limit_percentage']
        self.cycle_count = 0
        self.peak_equity = None
        self.last_state = None
        self.universe_cache: List[str] = []
        self.last_universe_refresh = datetime.min

        # Initialize new core components
        self.metrics_collector = MetricsCollector(logger=self.logger, app_config=self.app_config)
        self.anomaly_detector = AnomalyDetector(logger=self.logger, app_config=self.app_config)
        self.position_manager = PositionManager(
            logger=self.logger,
            app_config=self.app_config,
            metrics_collector=self.metrics_collector,
        )
        self.metrics_collector.position_manager = self.position_manager
        self.trading_engine = TradingEngine(logger=self.logger, position_manager=self.position_manager) # Pass PositionManager to TradingEngine
        self.guardrail = Guardrail(logger=self.logger, app_config=self.app_config)
        self.policy_manager = PolicyManager(logger=self.logger, app_config=self.app_config)
        self.executor = Executor(logger=self.logger, app_config=self.app_config, position_manager=self.position_manager)

    async def initialize_agents(self):
        """Initializes the master orchestrator and utility agents."""
        self.logger.info("Initializing agents...")
        
        self.voting_orchestrator = await create_agent(self.agent_config["voting_orchestrator_config"], self.agent_config, self.current_mode, self.mode_tool_allowlists)
        self.market_condition_agent = await create_agent(self.agent_config["market_condition_agent_config"], self.agent_config, self.current_mode, self.mode_tool_allowlists)
        self.volatility_screener_agent = await create_agent(self.agent_config["volatility_screener_agent_config"], self.agent_config, self.current_mode, self.mode_tool_allowlists)
        self.journaling_agent = await create_agent(self.agent_config["journaling_agent_config"], self.agent_config, self.current_mode, self.mode_tool_allowlists)
        self.risk_monitor_agent = await create_agent(self.agent_config["risk_monitor_agent_config"], self.agent_config, self.current_mode, self.mode_tool_allowlists)
        self.logger.info("All main agents initialized.")

    async def _run_agent_task(self, agent, task_payload: str, max_retries=1):
        """Helper to run a task on a given agent with logging.
        This simplified version expects task_payload to be a string.
        """
        agent_name = agent.name
        self.logger.info(f"Running task on '{agent_name}'...")
        self.logger.debug(f"Payload for '{agent_name}': {task_payload}")
        
        for attempt in range(max_retries + 1):
            try:
                res = await agent.run(task_payload)
                self.logger.debug(f"Raw response from '{agent_name}': {res}")
                return res
            except Exception as e:
                self.logger.error(f"Error in '{agent_name}': {e}")
                if attempt < max_retries:
                    self.logger.warning(f"Retrying task on '{agent_name}' (Attempt {attempt + 1}/{max_retries})...")
                    await asyncio.sleep(3)
                else:
                    self.logger.error(f"Task failed on '{agent_name}' after {max_retries + 1} attempts.") 
                    return None

    async def _get_current_market_state(self, current_policy: dict) -> dict:
        """
        Gathers necessary market data to form the current state for the TradingEngine.
        This includes current prices, open positions count, and total PnL.
        """
        self.logger.debug("Gathering current market state...")
        
        # Get open positions and PnL from PositionManager
        open_positions = self.position_manager.get_open_positions()
        open_positions_count = len(open_positions)
        # Consolidate required indicators from all enabled strategies
        required_indicators_per_symbol: Dict[str, Dict[str, Any]] = {} # e.g., {"BTCUSDT": {"interval": "1m", "indicators": ["rsi", "macd"]}}
        enabled_strategies = current_policy.get("enabled_strategies", [])

        for strategy_name in enabled_strategies:
            if strategy_name in STRATEGIES:
                strategy_cls = STRATEGIES[strategy_name]
                strategy_instance = strategy_cls() # Instantiate to get requirements
                reqs = strategy_instance.get_required_indicators(current_policy)
                for symbol_interval, details in reqs.items():
                    symbol = symbol_interval.split(":")[0] if ":" in symbol_interval else symbol_interval
                    interval = details.get("interval", "1m")
                    indicators_list = details.get("indicators", [])

                    key = f"{symbol}:{interval}"
                    if key not in required_indicators_per_symbol:
                        required_indicators_per_symbol[key] = {"interval": interval, "indicators": set()}
                    required_indicators_per_symbol[key]["indicators"].update(indicators_list)
            else:
                self.logger.warning(f"Strategy '{strategy_name}' not found for indicator requirements. Skipping.")

        all_fetched_indicators: Dict[str, Dict[str, Dict[str, Any]]] = {}
        current_prices: Dict[str, float] = {}
        binance_client = self.position_manager.binance_client # Use client from position manager
        symbols_for_prices = {symbol.split(":")[0] for symbol in required_indicators_per_symbol.keys()}
        symbols_for_prices.update(pos.get("symbol") for pos in open_positions if pos.get("symbol"))

        for symbol in sorted(symbols_for_prices):
            price = 0.0
            try:
                price = binance_client.get_live_price(symbol)
            except Exception as e:
                self.logger.error(f"Error fetching live price for {symbol}: {e}")
            current_prices[symbol] = price

        for symbol_interval, details in required_indicators_per_symbol.items():
            symbol = symbol_interval.split(":")[0]
            interval = details["interval"]
            indicators_list = list(details["indicators"]) # Convert set to list

            fetched_indicators = {}
            try:
                fetched_indicators = binance_client.get_technical_indicators(symbol=symbol, interval=interval, indicators_list=indicators_list)
            except Exception as e:
                self.logger.error(f"Error fetching technical indicators for {symbol} ({interval}) with list {indicators_list}: {e}")
            all_fetched_indicators.setdefault(symbol, {})[interval] = fetched_indicators


        pnl_snapshot = self.position_manager.get_pnl_snapshot(current_prices=current_prices)
        current_total_pnl = pnl_snapshot.get("total_pnl", 0.0)
        equity = self.trading_config['simulated_total_portfolio_value'] + current_total_pnl
        drawdown_pct = self._update_drawdown(equity)

        # Construct the state dictionary
        state = {
            "current_time": datetime.now().isoformat(),
            "open_positions": open_positions, # Pass full open positions for engine's logic
            "open_positions_count": open_positions_count,
            "current_total_pnl": current_total_pnl,
            "realized_pnl": pnl_snapshot.get("realized_pnl", 0.0),
            "unrealized_pnl": pnl_snapshot.get("unrealized_pnl", 0.0),
            "equity": equity,
            "drawdown_pct": drawdown_pct,
            "max_position_percentage": self.trading_config.get("max_position_percentage", 0.1),
            "current_prices": current_prices,
            "indicators": all_fetched_indicators
        }
        self.logger.debug(f"Current market state gathered: {state}")
        return state

    def _update_drawdown(self, equity: float) -> float:
        if equity <= 0:
            return 0.0
        if self.peak_equity is None or equity > self.peak_equity:
            self.peak_equity = equity
            return 0.0
        return (self.peak_equity - equity) / self.peak_equity

    def _get_universe_symbols(self) -> List[str]:
        refresh_minutes = self.trading_config.get("universe_refresh_minutes", 15)
        if (datetime.now() - self.last_universe_refresh).total_seconds() < refresh_minutes * 60:
            return list(self.universe_cache)

        top_n = int(self.trading_config.get("universe_top_n", 50))
        quote = self.trading_config.get("universe_quote", "USDT")
        exclusions = ("UP" + quote, "DOWN" + quote, "BULL" + quote, "BEAR" + quote)
        try:
            stats = self.position_manager.binance_client.get_24hr_ticker_statistics()
        except Exception as e:
            self.logger.error(f"Failed to fetch 24h ticker stats: {e}")
            return list(self.universe_cache) if self.universe_cache else ["BTCUSDT"]

        filtered = []
        for item in stats:
            symbol = item.get("symbol")
            if not symbol or not symbol.endswith(quote):
                continue
            if any(symbol.endswith(suffix) for suffix in exclusions):
                continue
            try:
                quote_volume = float(item.get("quoteVolume", 0.0))
            except Exception:
                quote_volume = 0.0
            filtered.append((symbol, quote_volume))

        filtered.sort(key=lambda x: x[1], reverse=True)
        universe = [sym for sym, _ in filtered[:top_n]]
        self.universe_cache = universe
        self.last_universe_refresh = datetime.now()
        return universe

    def _apply_universe_to_policy(self, current_policy: dict) -> dict:
        if not current_policy:
            return current_policy
        universe = self._get_universe_symbols()
        policy = json.loads(json.dumps(current_policy))
        for strategy_name in policy.get("enabled_strategies", []):
            overrides = policy.setdefault("param_overrides", {}).setdefault(strategy_name, {})
            symbols = overrides.get("symbols")
            if not symbols or symbols in ("UNIVERSE", "ALL"):
                overrides["symbols"] = universe
        return policy

    async def _trade_cycle(self):
        """
        Executes a single high-frequency trading cycle using the deterministic engine.
        """
        self.logger.info("--- Starting Deterministic Trade Cycle ---")
        
        # 1. Market data fetch & Feature/indicator compute
        current_policy = self._apply_universe_to_policy(self.policy_manager.load())
        self.logger.debug(f"Loaded policy: {current_policy}")

        current_state = await self._get_current_market_state(current_policy)
        self.last_state = current_state

        # --- GLOBAL_HALT Check ---
        halted, halt_reason = self.guardrail._get_global_halt_status()
        if halted:
            self.logger.warning(f"Orchestrator: System is in GLOBAL_HALT mode. Reason: {halt_reason}. Switching to monitoring mode.")
            # In monitoring mode, we skip engine.tick as no new BUY intents should be generated
            order_intents: List[OrderIntent] = [] # No new intents from engine if halted
        else:
            # 3. engine.tick(state, policy) -> List[OrderIntent]
            order_intents = self.trading_engine.tick(current_state, current_policy)
            self.logger.info(f"TradingEngine generated {len(order_intents)} order intents.")

        # 4. guardrail.filter(intents, state, policy)
        # Guardrail will handle filtering even if halted, allowing SELLs to pass
        approved_intents, rejected_intents = self.guardrail.filter(order_intents, current_state, current_policy)
        self.logger.info(f"Guardrail approved {len(approved_intents)} and rejected {len(rejected_intents)} intents.")

        # 5. executor.execute(approved_intents)
        if approved_intents:
            self.executor.execute(approved_intents)
        else:
            self.logger.info("No order intents approved for execution.")
        
        # 6. Metrics/log update (implicit in executor and guardrail for now)
        self.logger.info("--- Deterministic Trade Cycle Finished ---")


    async def _supervisor_cycle(self):
        """
        Executes low-frequency operations involving LLM agents for monitoring and policy proposals.
        """
        self.logger.info("--- Starting LLM Supervisor Cycle ---")
        summary_metrics = self.metrics_collector.get_summary_metrics()
        strategy_metrics = self.metrics_collector.get_strategy_metrics()
        anomalies = self.anomaly_detector.detect(summary_metrics, strategy_metrics)
        
        # Market condition agent
        self.logger.info("Checking current crypto market condition...")
        market_status_response = await self._run_agent_task(self.market_condition_agent, "Check the current crypto market condition.")
        self.logger.info(f"Market condition agent response: {market_status_response}")

        # Volatility screener agent
        self.logger.info("Scanning for volatile symbols...")
        volatility_scan_result = await self._run_agent_task(self.volatility_screener_agent, "Find a list of 2-3 volatile crypto symbols.")
        self.logger.info(f"Volatility screener agent response: {volatility_scan_result}")

        # Journaling agent
        if self.cycle_count % self.trading_config['journaling_interval_cycles'] == 0:
            self.logger.info("Running Journaling Task for Long-Term Memory...")
            task_payload = "Reflect on the most recent trading performance and create a new journal entry."   
            await self._run_agent_task(self.journaling_agent, task_payload)

        # Voting Orchestrator for policy change proposals
        self.logger.info("Requesting policy change proposal from Voting Orchestrator...")
        policy_payload = {
            "summary_metrics": summary_metrics,
            "strategy_metrics": strategy_metrics,
            "anomalies": anomalies,
            "market_condition": market_status_response,
            "volatility_scan": volatility_scan_result,
        }
        policy_task = (
            "Propose a policy change (enabled_strategies, param_overrides, max_positions, risk_mode) "
            "in JSON based on the following data:\n"
            + json.dumps(policy_payload, ensure_ascii=True)
        )
        policy_proposal_response = await self._run_agent_task(self.voting_orchestrator, policy_task)
        
        if policy_proposal_response:
            try:
                # Attempt to extract JSON from the response if the agent embeds it in text
                json_match = re.search(r'```json\n({.*?})\n```', policy_proposal_response, re.DOTALL)
                if json_match:
                    policy_change = json.loads(json_match.group(1))
                    self.logger.info(f"Policy change proposed by Voting Orchestrator: {policy_change}")
                    self.policy_manager.apply_policy_change(policy_change)
                else:
                    self.logger.warning("No JSON policy change found in Voting Orchestrator response.")
            except json.JSONDecodeError as e:
                self.logger.error(f"Failed to parse policy change JSON from Voting Orchestrator response: {e}")
        
        self.logger.info("--- LLM Supervisor Cycle Finished ---")

    async def _risk_monitor_cycle(self):
        if not self.last_state:
            self.logger.info("Risk monitor skipped: no state available yet.")
            return

        summary_metrics = self.metrics_collector.get_summary_metrics()
        strategy_metrics = self.metrics_collector.get_strategy_metrics()
        anomalies = self.anomaly_detector.detect(summary_metrics, strategy_metrics)

        risk_payload = {
            "summary_metrics": summary_metrics,
            "strategy_metrics": strategy_metrics,
            "anomalies": anomalies,
            "equity": self.last_state.get("equity"),
            "drawdown_pct": self.last_state.get("drawdown_pct"),
            "realized_pnl": self.last_state.get("realized_pnl"),
            "unrealized_pnl": self.last_state.get("unrealized_pnl"),
        }
        task = (
            "Assess live trading risk and return JSON with fields "
            "(risk_level: LOW|MEDIUM|HIGH, action: continue|de-risk|halt, reason). "
            "Context:\n" + json.dumps(risk_payload, ensure_ascii=True)
        )
        response = await self._run_agent_task(self.risk_monitor_agent, task)
        if not response:
            return

        if hasattr(response, "output") or hasattr(response, "error"):
            response_text = response.output or response.error or ""
        else:
            response_text = response
        json_match = re.search(r'({.*})', str(response_text), re.DOTALL)
        if not json_match:
            self.logger.warning("Risk monitor response did not contain JSON.")
            return

        try:
            decision = json.loads(json_match.group(1))
        except json.JSONDecodeError as e:
            self.logger.error(f"Risk monitor JSON parse error: {e}")
            return

        risk_level = str(decision.get("risk_level", "")).upper()
        action = str(decision.get("action", "")).lower()
        reason = decision.get("reason", "Risk monitor decision.")

        if not risk_level or not action:
            self.logger.warning("Risk monitor response missing risk_level/action; skipping.")
            return

        if "no context" in str(reason).lower() or "cannot assess" in str(reason).lower():
            self.logger.warning("Risk monitor returned no-context decision; ignoring.")
            return

        if action == "halt" or risk_level == "HIGH":
            self.guardrail._set_global_halt_status(True, f"Risk monitor: {reason}")
        elif action == "de-risk":
            self.policy_manager.apply_risk_mode("conservative", force=True)
            self.logger.warning(f"Risk monitor de-risk applied: {reason}")

    async def run(self):
        """The main, continuous orchestration loop."""
        await self.initialize_agents()
        if self.current_mode == "paper":
            try:
                self.guardrail._set_global_halt_status(False, "Auto-cleared on paper start")
            except Exception as e:
                self.logger.warning(f"Failed to auto-clear GLOBAL_HALT: {e}")
        # Reconcile exchange state on boot
        await self.position_manager.fetch_and_reconcile_exchange_state()
        self.logger.info(f"--- Starting Continuous Crypto Day Trader (PID: {os.getpid()}) ---")

        max_runtime_minutes = self.trading_config.get("max_runtime_minutes")
        run_deadline = None
        if isinstance(max_runtime_minutes, (int, float)) and max_runtime_minutes > 0:
            run_deadline = datetime.now() + timedelta(minutes=max_runtime_minutes)
            self.logger.info(f"Max runtime set: {max_runtime_minutes} minutes.")

        last_supervisor_run_time = datetime.min # Initialize to ensure it runs on first cycle
        last_risk_monitor_run_time = datetime.min

        try:
            while not self.stop_event.is_set():
                if run_deadline and datetime.now() >= run_deadline:
                    self.logger.info("Max runtime reached. Stopping orchestrator loop.")
                    break
                self.cycle_count += 1
                start_time = datetime.now()
                self.logger.info(f"========= Starting Cycle #{self.cycle_count} ({start_time.strftime('%Y-%m-%d %H:%M:%S')}) =========")

                try:
                    # Always run the deterministic trade cycle
                    await self._trade_cycle()
                    if self.stop_event.is_set(): break

                    risk_monitor_interval = self.trading_config.get("risk_monitor_interval_minutes", 2)
                    if (datetime.now() - last_risk_monitor_run_time).total_seconds() >= risk_monitor_interval * 60:
                        await self._risk_monitor_cycle()
                        last_risk_monitor_run_time = datetime.now()

                    # Run supervisor cycle at a lower frequency
                    if (datetime.now() - last_supervisor_run_time).total_seconds() >= self.trading_config['supervisor_interval_minutes'] * 60:
                        await self._supervisor_cycle()
                        last_supervisor_run_time = datetime.now()
                    else:
                        self.logger.info("Skipping supervisor cycle, not enough time has passed.")
                    
                    cycle_duration = (datetime.now() - start_time).total_seconds()
                    self.logger.info(f"Cycle #{self.cycle_count} completed in {cycle_duration:.2f}s.")        

                    wait_time = self.trading_config['monitoring_interval_seconds'] - cycle_duration
                    if wait_time > 0:
                        self.logger.info(f"Waiting for {wait_time:.2f} seconds...")
                        for _ in range(int(wait_time)):
                            if self.stop_event.is_set(): break
                            await asyncio.sleep(1)

                except Exception as e:
                    self.logger.error(f"An unexpected error occurred in the main loop: {e}", exc_info=True)   
                    if not self.stop_event.is_set():
                        await asyncio.sleep(self.trading_config['monitoring_interval_seconds'])
        finally:
            self.shutdown()
            self.logger.info("Orchestrator stop signal received. Main loop finished.")

    def shutdown(self):
        """Best-effort cleanup for long-running resources."""
        try:
            storage = getattr(self.position_manager, "storage", None)
            engine = getattr(storage, "engine", None)
            if engine:
                engine.dispose()
        except Exception as e:
            self.logger.warning(f"Orchestrator: Failed to dispose storage engine: {e}")

        try:
            handlers = list(getattr(self.logger, "handlers", []) or [])
            for handler in handlers:
                try:
                    handler.flush()
                    handler.close()
                except Exception:
                    pass
        except Exception:
            pass
