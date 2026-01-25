import json
import os
from datetime import datetime, timedelta
from typing import Any, Dict, List, Literal
import uuid

import pandas as pd
import pandas_ta as ta
import numpy as np
from src.registry import TOOL
from src.config.global_config import get_config
from src.engine.types import OrderIntent # Import OrderIntent

from .tools import Tool, AsyncTool, ToolResult

from .binance_client import BinanceClient
from binance.client import Client # Added for interval mapping

# The _read_trade_history function has been moved to src/execution/executor.py
# as the Executor is now solely responsible for trade history management.

@TOOL.register_module(name="buy_crypto_tool", force=True)
class BuyCryptoTool(AsyncTool):
    name = "buy_crypto_tool"
    description = (
        "Generates an OrderIntent to BUY a specified crypto symbol. "
        "This intent will be sent to the Guardrail and Executor for processing."
    )
    parameters = {
        "type": "object",
        "properties": {
            "symbol": {"type": "string", "description": "The crypto symbol to buy (e.g., 'BTCUSDT')."},
            "current_price": {"type": "number", "description": "The current price of the symbol."},
            "target_price": {"type": "number", "description": "The target price for taking profit.",},
            "stop_loss_price": {"type": "number", "description": "The stop-loss price to limit downside.",},
            "entry_indicators": {"type": "object", "description": "The technical indicators at the time of entry.",}
        },
        "required": ["symbol", "current_price", "target_price", "stop_loss_price", "entry_indicators"],
    }
    output_type = "object" # Returns an OrderIntent
    kind = "write" # This tool generates a write intent

    async def forward(
        self,
        symbol: str,
        current_price: float,
        target_price: float,
        stop_loss_price: float,
        entry_indicators: Dict[str, Any]
    ) -> ToolResult:
        try:
            config = get_config()
            trading_config = config['trading']
            
            max_investment_for_trade = trading_config['simulated_total_portfolio_value'] * trading_config['max_position_percentage']
            investment_amount = min(trading_config['default_trade_value_usdt'], max_investment_for_trade)
            
            if current_price <= 0:
                return ToolResult(output=None, error="Current price must be positive.")
            
            quantity_to_trade = investment_amount / current_price
            
            # Create an OrderIntent object
            order_intent = OrderIntent(
                symbol=symbol,
                order_type="BUY",
                quantity=round(quantity_to_trade, 6),
                price=current_price, # Assuming market order, but can be limit price if needed
                reason="LLM proposed new long entry",
                meta={ # Additional data needed for trade tracking in Executor
                    "target_price": target_price,
                    "stop_loss_price": stop_loss_price,
                    "entry_indicators": entry_indicators
                }
            )
            
            # Return the OrderIntent for further processing by Guardrail and Executor
            return ToolResult(output=order_intent, error=None)

        except Exception as e:
            error_message = f"Failed to generate BUY order intent for {symbol}: {e}"
            print(error_message)
            return ToolResult(output=None, error=error_message)


@TOOL.register_module(name="signal_invalidation_check_tool", force=True)
class SignalInvalidationCheckTool(AsyncTool):
    name = "signal_invalidation_check_tool"
    description = "A rule-based tool to check if the original entry signal for a trade is no longer valid based on the latest technical indicators. Returns a JSON with 'is_invalidated' and a 'reason'."
    parameters = {
        "type": "object",
        "properties": {
            "entry_indicators": {"type": "object", "description": "The technical indicators recorded at the time of trade entry.",},
            "latest_indicators": {"type": "object", "description": "The most recent technical indicators for the symbol.",},
            "position_type": {"type": "string", "enum": ["LONG", "SHORT"], "description": "The type of position being checked.",}
        },
        "required": ["entry_indicators", "latest_indicators", "position_type"],
    }
    output_type = "string"
    kind = "analysis"

    async def forward(self, entry_indicators: Dict[str, Any], latest_indicators: Dict[str, Any], position_type: Literal["LONG", "SHORT"]) -> ToolResult:
        is_invalidated = False
        reason = "Signal remains valid."

        try:
            latest_rsi = latest_indicators.get('rsi')
            latest_macd = latest_indicators.get('macd')
            latest_macd_signal = latest_indicators.get('macd_signal')

            if latest_rsi is None or latest_macd is None or latest_macd_signal is None:
                return ToolResult(output=None, error="Latest indicators are missing necessary data (RSI, MACD).")

            if position_type == "LONG":
                # Rule 1: RSI Overbought Condition
                if latest_rsi >= 70:
                    is_invalidated = True
                    reason = "Signal Invalidated: RSI has entered overbought territory (>= 70)."
                # Rule 2: Bearish MACD Crossover
                elif latest_macd < latest_macd_signal:
                    # To avoid firing on the entry candle, check if it was already crossed at entry
                    entry_macd = entry_indicators.get('macd')
                    entry_macd_signal = entry_indicators.get('macd_signal')
                    if entry_macd is not None and entry_macd_signal is not None and entry_macd > entry_macd_signal:
                        is_invalidated = True
                        reason = "Signal Invalidated: Bearish MACD crossover occurred after entry."

            elif position_type == "SHORT":
                # Rule 1: RSI Oversold Condition
                if latest_rsi <= 30:
                    is_invalidated = True
                    reason = "Signal Invalidated: RSI has entered oversold territory (<= 30)."
                # Rule 2: Bullish MACD Crossover
                elif latest_macd > latest_macd_signal:
                    # Check if it was already crossed at entry
                    entry_macd = entry_indicators.get('macd')
                    entry_macd_signal = entry_indicators.get('macd_signal')
                    if entry_macd is not None and entry_macd_signal is not None and entry_macd < entry_macd_signal:
                        is_invalidated = True
                        reason = "Signal Invalidated: Bullish MACD crossover occurred after entry."

            result = {"is_invalidated": is_invalidated, "reason": reason}
            return ToolResult(output=json.dumps(result), error=None)

        except Exception as e:
            return ToolResult(output=None, error=f"An error occurred during signal validation: {e}")


@TOOL.register_module(name="sell_crypto_tool", force=True)
class SellCryptoTool(AsyncTool):
    name = "sell_crypto_tool"
    description = (
        "Generates an OrderIntent to SELL a specified crypto symbol to close an open trade. "
        "This intent will be sent to the Guardrail and Executor for processing."
    )
    parameters = {
        "type": "object",
        "properties": {
            "trade_id": {"type": "string", "description": "The unique ID of the trade to close.",},
            "exit_price": {"type": "number", "description": "The current price of the symbol at the time of exit.",}
        },
        "required": ["trade_id", "exit_price"],
    }
    output_type = "object" # Returns an OrderIntent
    kind = "write" # This tool generates a write intent

    async def forward(self, trade_id: str, exit_price: float) -> ToolResult:
        try:
            # Note: _read_trade_history is now in Executor, need to adapt if this tool needs it
            # For now, it will assume the trade details are passed or fetched differently if needed.
            # This tool's main purpose is to generate the intent, not manage history.
            
            # Placeholder for fetching trade details if absolutely necessary
            # history = _read_trade_history() # Not available directly here
            # trade_to_close = None 
            # for trade in history:
            #     if trade.get("trade_id") == trade_id:
            #         trade_to_close = trade
            #         break

            # Assuming necessary trade details (symbol, quantity, position_type) are derived
            # from the context in which this tool is called, or will be part of 'meta'
            # For simplicity, we'll use dummy values for now that would be replaced by actual lookup
            symbol = "UNKNOWN_SYMBOL" # Placeholder
            quantity = 0.0 # Placeholder
            position_type = "UNKNOWN" # Placeholder

            # In a real scenario, the LLM using this tool would need a mechanism
            # to retrieve the symbol and quantity from the open trade being closed.
            # This is a simplification based on the current prompt structure.
            # The Executor will be responsible for looking up the full trade details.

            # Create an OrderIntent object for selling
            order_intent = OrderIntent(
                symbol=symbol, # This would come from the trade being closed
                order_type="SELL",
                quantity=quantity, # This would come from the trade being closed
                price=exit_price, # The price at which the intent was generated
                reason=f"LLM proposed to close trade {trade_id}",
                meta={ # Additional data needed for trade tracking in Executor
                    "trade_id": trade_id,
                    "exit_price": exit_price,
                    # Other relevant details from the trade to close would go here
                }
            )
            
            return ToolResult(output=order_intent, error=None)

        except Exception as e:
            error_message = f"Failed to generate SELL order intent for trade {trade_id}: {e}"
            print(error_message)
            return ToolResult(output=None, error=error_message)


@TOOL.register_module(name="read_trade_history_tool", force=True)
class ReadTradeHistoryTool(AsyncTool):
    name = "read_trade_history_tool"
    description = "Reads and returns the trade history. Can be limited to the most recent 'n' trades."
    parameters = {
        "type": "object",
        "properties": {
            "last_n": {
                "type": "integer",
                "description": "The number of most recent trades to return. If 0 or omitted, returns all trades.",
                "default": 0,
                "nullable": True
            }
        },
        "required": [],
    }
    output_type = "string"
    kind = "read"

    async def forward(self, last_n: int = 0) -> ToolResult:
        return ToolResult(output="[]", error="Trade history must be accessed via Executor's methods for now.")


@TOOL.register_module(name="append_to_journal_tool", force=True)
class AppendToJournalTool(AsyncTool):
    name = "append_to_journal_tool"
    description = "Appends a string of text to the `trading_journal.md` file."
    parameters = {
        "type": "object",
        "properties": {
            "text_to_append": {"type": "string", "description": "The markdown-formatted string to append to the journal.",}
        },
        "required": ["text_to_append"],
    }
    output_type = "string"
    kind = "write"

    async def forward(self, text_to_append: str) -> ToolResult:
        try:
            journal_file = "trading_journal.md"
            with open(journal_file, "a") as f:
                # Ensure there's a newline before the new entry
                f.write("\n\n" + text_to_append)
            
            success_message = f"Successfully appended content to {journal_file}. "
            return ToolResult(output=success_message, error=None)
        except Exception as e:
            return ToolResult(output=None, error=f"Failed to append to journal: {e}")

@TOOL.register_module(name="get_live_price_tool", force=True)
class GetLivePriceTool(AsyncTool):
    name = "get_live_price_tool"
    description = "Fetches the current live price for a given crypto symbol (e.g., 'BTCUSDT')."
    parameters = {
        "type": "object",
        "properties": {
            "symbol": {"type": "string", "description": "The crypto symbol (e.g., 'BTCUSDT')."}
        },
        "required": ["symbol"],
    }
    output_type = "number"
    kind = "read"

    async def forward(self, symbol: str) -> ToolResult:
        try:
            binance_client = BinanceClient()
            price = binance_client.get_live_price(symbol)
            if price > 0:
                return ToolResult(output=price, error=None)
            else:
                return ToolResult(output=None, error=f"Could not fetch live price for {symbol}.")
        except Exception as e:
            return ToolResult(output=None, error=f"Error fetching live price for {symbol}: {e}")


@TOOL.register_module(name="get_technical_indicators_tool", force=True)
class GetTechnicalIndicatorsTool(AsyncTool):
    name = "get_technical_indicators_tool"
    description = "Fetches technical indicators (RSI, MACD, etc.) for a given crypto symbol. Returns a dictionary of indicators."
    parameters = {
        "type": "object",
        "properties": {
            "symbol": {"type": "string", "description": "The crypto symbol (e.g., 'BTCUSDT')."},
            "interval": {"type": "string", "description": "Kline interval (e.g., '1m', '5m', '1h'). Defaults to '1m'.", "nullable": True}
        },
        "required": ["symbol"],
    }
    output_type = "object" # Will return a dictionary
    kind = "analysis"

    async def forward(self, symbol: str, interval: str = "1m") -> ToolResult:
        try:
            binance_client = BinanceClient()
            
            # Map string interval to Binance Client constant
            interval_map = {
                "1m": Client.KLINE_INTERVAL_1MINUTE,
                "3m": Client.KLINE_INTERVAL_3MINUTE,
                "5m": Client.KLINE_INTERVAL_5MINUTE,
                "15m": Client.KLINE_INTERVAL_15MINUTE,
                "30m": Client.KLINE_INTERVAL_30MINUTE,
                "1h": Client.KLINE_INTERVAL_1HOUR,
                "2h": Client.KLINE_INTERVAL_2HOUR,
                "4h": Client.KLINE_INTERVAL_4HOUR,
                "6h": Client.KLINE_INTERVAL_6HOUR,
                "8h": Client.KLINE_INTERVAL_8HOUR,
                "12h": Client.KLINE_INTERVAL_12HOUR,
                "1d": Client.KLINE_INTERVAL_1DAY,
                "3d": Client.KLINE_INTERVAL_3DAY,
                "1w": Client.KLINE_INTERVAL_1WEEK,
                "1M": Client.KLINE_INTERVAL_1MONTH,
            }
            binance_interval = interval_map.get(interval)

            if binance_interval is None:
                return ToolResult(output=None, error=f"Invalid kline interval: {interval}. Please use one of {list(interval_map.keys())}.")

            
            indicators = binance_client.get_technical_indicators(symbol, interval=binance_interval)
            if indicators:
                return ToolResult(output=indicators, error=None)
            else:
                return ToolResult(output=None, error=f"Could not fetch technical indicators for {symbol}.")
        except Exception as e:
            return ToolResult(output=None, error=f"Error fetching technical indicators for {symbol}: {e}")

@TOOL.register_module(name="get_market_condition_tool", force=True)
class GetMarketConditionTool(AsyncTool):
    name = "get_market_condition_tool"
    description = "Analyzes the 24-hour price change of BTCUSDT to determine the general market condition (ACTIVE, NORMAL, or FLAT)."
    parameters = {
        "type": "object",
        "properties": {},
        "required": [],
    }
    output_type = "string"
    kind = "analysis"

    async def forward(self) -> ToolResult:
        try:
            binance_client = BinanceClient()
            change_percent = binance_client.get_24h_price_change_percent("BTCUSDT")
            
            abs_change = abs(change_percent)
            
            if abs_change > 2.0:
                condition = "ACTIVE"
            elif abs_change < 0.75:
                condition = "FLAT"
            else:
                condition = "NORMAL"
            
            return ToolResult(output=condition, error=None)
        except Exception as e:
            return ToolResult(output=None, error=f"Error determining market condition: {e}")

@TOOL.register_module(name="simulate_trade_outcome_tool", force=True)
class SimulateTradeOutcomeTool(AsyncTool):
    name = "simulate_trade_outcome_tool"
    description = "Calculates the potential profit or loss for a simulated trade without executing it."
    parameters = {
        "type": "object",
        "properties": {
            "entry_price": {"type": "number", "description": "The simulated entry price.",},
            "quantity": {"type": "number", "description": "The simulated quantity to trade.",},
            "position_type": {"type": "string", "enum": ["LONG", "SHORT"], "description": "The position type.",},
            "target_price": {"type": "number", "description": "The target price for taking profit.",},
            "stop_loss_price": {"type": "number", "description": "The stop-loss price to limit downside.",}
        },
        "required": ["entry_price", "quantity", "position_type", "target_price", "stop_loss_price"],
    }
    output_type = "string"
    kind = "analysis"

    async def forward(self, entry_price: float, quantity: float, position_type: str, target_price: float, stop_loss_price: float) -> ToolResult:
        if position_type == "LONG":
            potential_profit = (target_price - entry_price) * quantity
            potential_loss = (stop_loss_price - entry_price) * quantity
        elif position_type == "SHORT":
            potential_profit = (entry_price - target_price) * quantity
            potential_loss = (entry_price - stop_loss_price) * quantity
        else:
            return ToolResult(output=None, error="Invalid position_type. Must be 'LONG' or 'SHORT'.")
            
        result_string = f"Simulated Outcome: Potential Profit = ${potential_profit:.2f}, Potential Loss = ${potential_loss:.2f}"
        return ToolResult(output=result_string, error=None)

@TOOL.register_module(name="generate_performance_report_tool", force=True)
class GeneratePerformanceReportTool(AsyncTool):
    name = "generate_performance_report_tool"
    description = "Analyzes the trade history and generates a performance report."
    parameters = {
        "type": "object",
        "properties": {},
        "required": [],
    }
    output_type = "string"
    kind = "analysis"

    async def forward(self) -> ToolResult:
        return ToolResult(output="Performance report tool output needs access to trade history via Executor.", error=None)


# --- NEW SUB-ANALYSIS TOOLS for Extensible Technical Agent ---

@TOOL.register_module(name="analyze_rsi_tool", force=True)
class AnalyzeRsiTool(Tool):
    name = "analyze_rsi_tool"
    description = "Analyzes an RSI value and returns a micro-vote ('BUY', 'SELL', 'HOLD') and a reason in JSON format."
    parameters = {
        "type": "object",
        "properties": {
            "rsi": {"type": "number", "description": "The RSI value to analyze."}
        },
        "required": ["rsi"],
    }
    output_type = "string"
    kind = "analysis"

    def forward(self, rsi: float) -> ToolResult:
        vote = "HOLD"
        reason = "RSI is in a neutral zone."
        if rsi <= 30:
            vote = "BUY"
            reason = "RSI is in oversold territory (<= 30), indicating a potential price rebound."
        elif rsi >= 70:
            vote = "SELL"
            reason = "RSI is in overbought territory (>= 70), indicating a potential price correction."
        
        result = {"indicator": "RSI", "vote": vote, "reason": reason}
        return ToolResult(output=json.dumps(result), error=None)


@TOOL.register_module(name="analyze_macd_tool", force=True)
class AnalyzeMacdTool(Tool):
    name = "analyze_macd_tool"
    description = "Analyzes MACD and Signal lines to detect crossovers and returns a micro-vote ('BUY', 'SELL', 'HOLD') and a reason in JSON format."
    parameters = {
        "type": "object",
        "properties": {
            "macd": {"type": "number", "description": "The current MACD line value."},
            "macd_signal": {"type": "number", "description": "The current Signal line value."},
            "prev_macd": {"type": "number", "description": "The previous MACD line value."},
            "prev_macd_signal": {"type": "number", "description": "The previous Signal line value."}
        },
        "required": ["macd", "macd_signal", "prev_macd", "prev_macd_signal"],
    }
    output_type = "string"
    kind = "analysis"

    def forward(self, macd: float, macd_signal: float, prev_macd: float, prev_macd_signal: float) -> ToolResult:
        vote = "HOLD"
        reason = "No significant MACD crossover detected."

        # Check for Bullish Crossover (MACD crosses above Signal)
        if prev_macd <= prev_macd_signal and macd > macd_signal:
            vote = "BUY"
            reason = "Bullish Crossover: MACD line has crossed above the Signal line."
        
        # Check for Bearish Crossover (MACD crosses below Signal)
        elif prev_macd >= prev_macd_signal and macd < macd_signal:
            vote = "SELL"
            reason = "Bearish Crossover: MACD line has crossed below the Signal line."
            
        result = {"indicator": "MACD", "vote": vote, "reason": reason}
        return ToolResult(output=json.dumps(result), error=None)

@TOOL.register_module(name="get_volatile_symbols_tool", force=True)
class GetVolatileSymbolsTool(AsyncTool):
    name = "get_volatile_symbols_tool"
    description = (
        "Identifies and returns a list of highly volatile crypto symbols from Binance. "
        "It uses 24hr ticker data for initial filtering and minute-level kline data "
        "to calculate short-term volatility (standard deviation of price changes)."
    )
    parameters = {
        "type": "object",
        "properties": {
            "num_symbols": {
                "type": "integer",
                "description": "The number of top volatile symbols to return.",
                "default": 3,
                "nullable": True
            },
            "min_24hr_volume_usdt": {
                "type": "number",
                "description": "Minimum 24hr quote volume in USDT for a symbol to be considered.",
                "default": 1000000.0, # Example: 1 million USDT
                "nullable": True
            },
            "kline_interval": {
                "type": "string",
                "description": "Kline interval for short-term volatility calculation (e.g., '1m', '5m').",
                "default": "1m",
                "nullable": True
            },
            "kline_limit": {
                "type": "integer",
                "description": "Number of klines to fetch for short-term volatility calculation (e.g., 60 for last 60 minutes).",
                "default": 60,
                "nullable": True
            },
            "top_n_24hr_filter": {
                "type": "integer",
                "description": "Number of symbols to select from 24hr data for detailed kline analysis.",
                "default": 50,
                "nullable": True
            }
        },
        "required": [],
    }
    output_type = "object" # Returns a JSON string of a list of symbols
    kind = "analysis"

    async def forward(
        self,
        num_symbols: int = 3,
        min_24hr_volume_usdt: float = 1000000.0,
        kline_interval: str = "1m",
        kline_limit: int = 60,
        top_n_24hr_filter: int = 50,
    ) -> ToolResult:
        try:
            binance_client = BinanceClient()

            # Step 1: Fetch 24hr Ticker Statistics for all symbols
            all_tickers = binance_client.get_24hr_ticker_statistics()
            
            if not all_tickers:
                return ToolResult(output=None, error="Failed to fetch 24hr ticker statistics.")

            # Filter and sort by 24hr volume and price change
            filtered_tickers = []
            for ticker in all_tickers:
                try:
                    symbol = ticker['symbol']
                    # Filter only USDT pairs for simplicity and focus on liquid markets
                    if not symbol.endswith('USDT'):
                        continue

                    # Ensure numeric values are converted to float
                    volume = float(ticker.get('quoteVolume', 0))
                    price_change_percent = float(ticker.get('priceChangePercent', 0))

                    if volume >= min_24hr_volume_usdt:
                        filtered_tickers.append({
                            'symbol': symbol,
                            'volume': volume,
                            'price_change_percent': abs(price_change_percent) # Use absolute value for volatility
                        })
                except ValueError as e:
                    print(f"Skipping ticker {ticker.get('symbol')} due to data conversion error: {e}")
                    continue
                except KeyError as e:
                    print(f"Skipping ticker due to missing key: {e} in {ticker}")
                    continue
            
            if not filtered_tickers:
                return ToolResult(output=None, error="No symbols found meeting volume criteria.")

            # Sort by absolute price change percent and take top N for detailed analysis
            filtered_tickers.sort(key=lambda x: x['price_change_percent'], reverse=True)
            top_24hr_symbols = [t['symbol'] for t in filtered_tickers[:top_n_24hr_filter]]

            if not top_24hr_symbols:
                return ToolResult(output=None, error="No symbols remaining after 24hr filter for kline analysis.")

            # Step 2: Calculate short-term volatility using kline data for top symbols
            volatile_symbols_with_score = []
            for symbol in top_24hr_symbols:
                klines = binance_client.get_klines_data(symbol, kline_interval, kline_limit)
                
                if not klines:
                    continue

                df = pd.DataFrame(klines, columns=[
                    'timestamp', 'open', 'high', 'low', 'close', 'volume',
                    'close_time', 'quote_asset_volume', 'number_of_trades',
                    'taker_buy_base_asset_volume', 'taker_buy_quote_asset_volume', 'ignore'
                ])
                df['close'] = df['close'].astype(float)

                # Calculate standard deviation of close prices as a volatility measure
                # Using 1-minute interval, so std dev of last 60 closes is ~ hourly volatility
                if len(df['close']) > 1:
                    volatility_score = np.std(df['close'].pct_change().dropna()) # Percentage change std dev
                    if not np.isnan(volatility_score):
                        volatile_symbols_with_score.append({'symbol': symbol, 'volatility': volatility_score})
            
            if not volatile_symbols_with_score:
                return ToolResult(output=None, error="No volatile symbols found after kline analysis.")

            # Sort by volatility score (highest first) and return top N
            volatile_symbols_with_score.sort(key=lambda x: x['volatility'], reverse=True)
            final_volatile_symbols = [d['symbol'] for d in volatile_symbols_with_score[:num_symbols]]

            if not final_volatile_symbols:
                return ToolResult(output=None, error="Could not identify any volatile symbols.")

            return ToolResult(output=json.dumps(final_volatile_symbols), error=None)

        except Exception as e:
            error_message = f"Failed to get volatile symbols: {e}"
            print(error_message)
            return ToolResult(output=None, error=error_message)
