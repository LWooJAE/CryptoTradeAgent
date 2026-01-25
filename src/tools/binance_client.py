import os
from datetime import datetime
from binance.client import Client
from dotenv import load_dotenv
import pandas as pd
import pandas_ta as ta
import numpy as np
from typing import Any, Dict, List
from tenacity import retry, stop_after_attempt, wait_exponential, RetryError

# Define a retry strategy for Binance API calls
RETRY_STRATEGY = retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=2, max=10),
    reraise=True # Re-raise the last exception if retries are exhausted
)
load_dotenv()

class BinanceClient:
    def __init__(self):
        binance_mode = os.getenv("BINANCE_MODE", "testnet").lower()
        if binance_mode not in ["testnet", "live", "paper"]:
            raise ValueError("BINANCE_MODE must be 'testnet', 'live', or 'paper' in .env file.")
        
        self.mode = binance_mode
        self.testnet = binance_mode in ["testnet", "paper"]
        self.price_cache: Dict[str, float] = {}

        if self.mode in ["paper", "testnet"]:
            self.api_key = os.getenv("BINANCE_TESTNET_API_KEY")
            self.api_secret = os.getenv("BINANCE_TESTNET_API_SECRET")
            if not self.api_key or not self.api_secret:
                raise ValueError("BINANCE_TESTNET_API_KEY and BINANCE_TESTNET_API_SECRET must be set in .env file for testnet/paper mode.")
        else:
            self.api_key = os.getenv("BINANCE_LIVE_API_KEY")
            self.api_secret = os.getenv("BINANCE_LIVE_API_SECRET")
            if not self.api_key or not self.api_secret:
                raise ValueError("BINANCE_LIVE_API_KEY and BINANCE_LIVE_API_SECRET must be set in .env file for live mode.")
        
        self.client = Client(self.api_key, self.api_secret, testnet=self.testnet)
        print(f"Binance client initialized for {binance_mode}.")

    def _get_min_klines_limit(self, indicators_list: List[str]) -> int:
        """
        Determines the minimum klines limit required for a given list of indicators.
        Each indicator has a default `length` (window size).
        """
        min_limit = 1 # Always need at least 1 kline
        
        # Default lengths for common indicators (from pandas_ta)
        indicator_lengths = {
            "rsi": 14, "macd": 26, "sma_20": 20, "bbands": 20,
            "atr": 14, "adx": 14, "donchian": 20, "bb_percent": 20 # BBands length
        }

        for indicator in indicators_list:
            if indicator.startswith("sma_") or indicator.startswith("ema_"):
                try:
                    length = int(indicator.split('_')[1])
                    min_limit = max(min_limit, length)
                except (ValueError, IndexError):
                    pass
                continue

            if indicator in ["bb_lower", "bb_middle", "bb_upper", "bb_percent"]:
                min_limit = max(min_limit, indicator_lengths.get("bbands", 20))
                continue

            if indicator in ["macd", "macd_signal", "macd_hist"]:
                min_limit = max(min_limit, indicator_lengths.get("macd", 26))
                continue

            if indicator in ["donchian_lower", "donchian_middle", "donchian_upper"]:
                min_limit = max(min_limit, indicator_lengths.get("donchian", 20))
                continue

            min_limit = max(min_limit, indicator_lengths.get(indicator, 1))
        
        return min_limit + 1 # Add 1 for the shift operation, to ensure enough data points

    @RETRY_STRATEGY
    def get_live_price(self, symbol: str) -> float:
        """Fetch the latest price for a given symbol."""
        ticker = self.client.get_symbol_ticker(symbol=symbol)
        price = float(ticker['price'])
        self.price_cache[symbol] = price
        return price

    @RETRY_STRATEGY
    def get_technical_indicators(self, symbol: str, interval=Client.KLINE_INTERVAL_1MINUTE, indicators_list: List[str] = None) -> dict:
        """Fetch klines and calculate technical indicators (RSI, MACD)."""
        indicators_list = indicators_list if indicators_list else []
        if not indicators_list:
            return {}

        required_limit = self._get_min_klines_limit(indicators_list)
        
        klines = self.client.get_klines(symbol=symbol, interval=interval, limit=required_limit)
        if not klines:
            return {}

        df = pd.DataFrame(klines, columns=[
            'timestamp', 'open', 'high', 'low', 'close', 'volume',
            'close_time', 'quote_asset_volume', 'number_of_trades',
            'taker_buy_base_asset_volume', 'taker_buy_quote_asset_volume', 'ignore'
        ])
        df['close'] = df['close'].astype(float)
        df['high'] = df['high'].astype(float)
        df['low'] = df['low'].astype(float)

        needs_rsi = "rsi" in indicators_list
        needs_macd = any(i in indicators_list for i in ["macd", "macd_signal", "macd_hist"])
        needs_sma_20 = "sma_20" in indicators_list
        needs_bbands = any(i in indicators_list for i in ["bb_lower", "bb_middle", "bb_upper", "bb_percent"])
        needs_atr = "atr" in indicators_list
        needs_adx = "adx" in indicators_list
        needs_donchian = any(i in indicators_list for i in ["donchian_lower", "donchian_middle", "donchian_upper"])

        if needs_rsi:
            df.ta.rsi(length=14, append=True)
        if needs_macd:
            df.ta.macd(fast=12, slow=26, signal=9, append=True)
        if needs_sma_20:
            df.ta.sma(length=20, append=True)
        if needs_bbands:
            df.ta.bbands(length=20, append=True)
        if needs_atr:
            df.ta.atr(length=14, append=True)
        if needs_adx:
            df.ta.adx(length=14, append=True)
        if needs_donchian:
            df.ta.donchian(lower_length=20, upper_length=20, append=True)
        
        # Calculate BB Width Percentile manually (as pandas_ta doesn't have it directly)
        if needs_bbands and 'BBL_20_2' in df and 'BBU_20_2' in df:
            df['BB_WIDTH'] = df['BBU_20_2'] - df['BBL_20_2']
            df['BB_PERCENT'] = (df['close'] - df['BBL_20_2']) / df['BB_WIDTH']
        elif needs_bbands:
            df['BB_WIDTH'] = np.nan
            df['BB_PERCENT'] = np.nan


        shift_cols = []
        if needs_rsi:
            shift_cols.append('RSI_14')
        if needs_macd:
            shift_cols.extend(['MACD_12_26_9', 'MACDs_12_26_9', 'MACDh_12_26_9'])
        if needs_sma_20:
            shift_cols.append('SMA_20')
        if needs_bbands:
            shift_cols.extend(['BBL_20_2', 'BBM_20_2', 'BBU_20_2', 'BB_WIDTH', 'BB_PERCENT'])
        if needs_atr:
            shift_cols.append('ATR_14')
        if needs_adx:
            shift_cols.append('ADX_14')
        if needs_donchian:
            shift_cols.extend(['DCL_20', 'DCM_20', 'DCU_20'])

        for col in shift_cols:
            if col in df:
                df[col] = df[col].shift(1)

        latest_indicators = df.iloc[-1]
        result: Dict[str, Any] = {}
        if "rsi" in indicators_list:
            result["rsi"] = latest_indicators.get("RSI_14")
        if "macd" in indicators_list:
            result["macd"] = latest_indicators.get("MACD_12_26_9")
        if "macd_signal" in indicators_list:
            result["macd_signal"] = latest_indicators.get("MACDs_12_26_9")
        if "macd_hist" in indicators_list:
            result["macd_hist"] = latest_indicators.get("MACDh_12_26_9")
        if "sma_20" in indicators_list:
            result["sma_20"] = latest_indicators.get("SMA_20")
        if "bb_lower" in indicators_list:
            result["bb_lower"] = latest_indicators.get("BBL_20_2")
        if "bb_middle" in indicators_list:
            result["bb_middle"] = latest_indicators.get("BBM_20_2")
        if "bb_upper" in indicators_list:
            result["bb_upper"] = latest_indicators.get("BBU_20_2")
        if "atr" in indicators_list:
            result["atr"] = latest_indicators.get("ATR_14")
        if "adx" in indicators_list:
            result["adx"] = latest_indicators.get("ADX_14")
        if "donchian_lower" in indicators_list:
            result["donchian_lower"] = latest_indicators.get("DCL_20")
        if "donchian_middle" in indicators_list:
            result["donchian_middle"] = latest_indicators.get("DCM_20")
        if "donchian_upper" in indicators_list:
            result["donchian_upper"] = latest_indicators.get("DCU_20")
        if "bb_percent" in indicators_list:
            result["bb_percent"] = latest_indicators.get("BB_PERCENT")
        return result


    @RETRY_STRATEGY
    def get_24h_price_change_percent(self, symbol: str) -> float:
        """Fetch the 24-hour price change percentage for a given symbol."""
        ticker = self.client.get_ticker(symbol=symbol)
        return float(ticker['priceChangePercent'])

    @RETRY_STRATEGY
    def get_24hr_ticker_statistics(self, symbol: str = None) -> list[dict[str, Any]]:
        """
        Fetch 24hr ticker price change statistics for all symbols or a specific symbol.
        Returns a list of dictionaries with statistics like priceChangePercent, volume, highPrice, lowPrice.
        """
        if symbol:
            # If a symbol is specified, get ticker for that symbol only
            ticker_data = [self.client.get_ticker(symbol=symbol)]
        else:
            # If no symbol, get all 24hr tickers
            ticker_data = self.client.get_ticker() # get_ticker() without symbol returns all
        return ticker_data

    @RETRY_STRATEGY
    def get_klines_data(self, symbol: str, interval: str, limit: int) -> list[list[Any]]:
        """
        Fetch kline (candlestick) data for a given symbol, interval, and limit.
        Returns a list of kline data.
        """
        # client.KLINE_INTERVAL_1MINUTE, Client.KLINE_INTERVAL_5MINUTE etc.
        klines = self.client.get_klines(symbol=symbol, interval=interval, limit=limit)
        return klines


    @RETRY_STRATEGY
    def get_all_open_positions(self) -> List[Dict[str, Any]]:
        """
        Fetches all assets with non-zero balance from the exchange.
        Returns a list of dictionaries, each representing an open position.
        """
        if self.mode == "paper":
            return []
        account_info = self.client.get_account()
        positions = []
        for balance in account_info['balances']:
            asset = balance['asset']
            free = float(balance['free'])
            locked = float(balance['locked'])
            total = free + locked
            
            # Filter out assets with zero total balance
            if total > 0.00000001 and asset not in ["USDT", "BUSD", "USD"]: # Exclude stablecoins for position tracking
                # For simplicity, assume all non-stablecoin assets with balance are "open positions"
                # In a real system, you'd track entry price etc.
                positions.append({
                    "symbol": asset + "USDT", # Assuming USDT pairs
                    "asset": asset,
                    "free": free,
                    "locked": locked,
                    "total_balance": total,
                    "position_type": "LONG" # Assume long for simplicity
                })
        return positions

    @RETRY_STRATEGY
    def get_all_open_orders(self) -> List[Dict[str, Any]]:
        """
        Fetches all currently open orders from the exchange.
        Returns a list of dictionaries, each representing an open order.
        """
        if self.mode == "paper":
            return []
        open_orders = self.client.get_open_orders()
        # You might want to process and simplify the returned data here
        return open_orders

    @RETRY_STRATEGY
    def get_order_by_client_id(self, symbol: str, client_order_id: str) -> Dict[str, Any]:
        """
        Fetch an order by client order id.
        Returns the raw order dict or raises on failure.
        """
        return self.client.get_order(symbol=symbol, origClientOrderId=client_order_id)

    @RETRY_STRATEGY
    def create_market_order(self, symbol: str, side: str, quantity: float, clientOrderId: str = None) -> dict:
        """
        Creates a market order.
        :param symbol: The trading pair (e.g., 'BTCUSDT').
        :param side: 'BUY' or 'SELL'.
        :param quantity: The amount to trade.
        :param clientOrderId: A unique ID for the order, used for idempotency.
        """
        try:
            if self.mode == "paper":
                price = self.price_cache.get(symbol, 0.0)
                if price <= 0:
                    raise ValueError(f"No cached price available for {symbol} in paper mode.")
                order_id = int(datetime.utcnow().timestamp() * 1000)
                executed_qty = float(quantity)
                cummulative_quote_qty = executed_qty * price
                fill = {"price": price, "qty": executed_qty, "commission": 0.0, "commissionAsset": "USDT"}
                return {
                    "orderId": order_id,
                    "clientOrderId": clientOrderId,
                    "symbol": symbol,
                    "side": side,
                    "status": "FILLED",
                    "executedQty": executed_qty,
                    "cummulativeQuoteQty": cummulative_quote_qty,
                    "fills": [fill],
                    "avgPrice": price,
                    "orderTime": order_id,
                    "updateTime": order_id,
                    "rawResponse": {"paper": True},
                }

            print(f"Creating market order: {side} {quantity} {symbol} (Client Order ID: {clientOrderId})")
            order_params = {
                "symbol": symbol,
                "side": side,
                "type": Client.ORDER_TYPE_MARKET,
                "quantity": quantity
            }
            if clientOrderId:
                order_params["newClientOrderId"] = clientOrderId
            
            order = self.client.create_order(**order_params)
            print(f"Order created successfully: {order}")

            # Enhance return information
            executed_qty = float(order.get("executedQty", 0))
            cummulative_quote_qty = float(order.get("cummulativeQuoteQty", 0))
            fills = order.get("fills", [])
            
            avg_price = 0.0
            if executed_qty > 0:
                # Calculate average price from fills
                total_traded_value = sum(float(fill['price']) * float(fill['qty']) for fill in fills)
                avg_price = total_traded_value / executed_qty

            enhanced_order_info = {
                "orderId": order.get("orderId"),
                "clientOrderId": order.get("clientOrderId"),
                "symbol": order.get("symbol"),
                "side": order.get("side"),
                "status": order.get("status"),
                "executedQty": executed_qty,
                "cummulativeQuoteQty": cummulative_quote_qty,
                "fills": [{"price": float(f['price']), "qty": float(f['qty']), "commission": float(f['commission']), "commissionAsset": f['commissionAsset']} for f in fills],
                "avgPrice": avg_price,
                "orderTime": order.get("time"), # Order creation time
                "updateTime": order.get("updateTime"), # Last update time
                "rawResponse": order # Include raw response for debugging/completeness
            }
            return enhanced_order_info
        except RetryError as e:
            print(f"Market order for {symbol} failed after multiple retries: {e}")
            raise # Re-raise to propagate the failure


if __name__ == '__main__':
    # For testing the client directly
    client = BinanceClient()
    # Test 1: Get live price
    price = client.get_live_price("BTCUSDT")
    print(f"Live price of BTCUSDT: {price}")
    # Test 2: Get technical indicators
    indicators = client.get_technical_indicators("BTCUSDT")
    print(f"Technical indicators for BTCUSDT: {indicators}")
    # Test 3: Create a test buy order
    # Ensure your testnet account has sufficient funds (e.g., USDT)
    # Be cautious with order creation, even on testnet
    # test_order = client.create_market_order("BTCUSDT", "BUY", 0.001)
    # print(f"Test order result: {test_order}")
