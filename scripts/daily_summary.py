import json
import os
import sqlite3
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "workdir_day_trader" / "trading.db"
TRADE_LOG = ROOT / "trade_log.json"


def load_last_prices():
    prices = {}
    if not TRADE_LOG.exists():
        return prices
    lines = [l for l in TRADE_LOG.read_text(encoding="utf-8").splitlines() if l.strip()]
    for line in lines:
        try:
            event = json.loads(line)
        except Exception:
            continue
        intent = event.get("intent", {})
        sym = intent.get("symbol")
        price = intent.get("price")
        if sym and isinstance(price, (int, float)):
            prices[sym] = float(price)
    return prices


def load_positions():
    if not DB_PATH.exists():
        return []
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='positions'")
    if cur.fetchone() is None:
        conn.close()
        return []
    cur.execute(
        "SELECT symbol, quantity, avg_entry_price, position_type, target_price, stop_loss_price, strategy_name "
        "FROM positions"
    )
    rows = cur.fetchall()
    conn.close()
    return rows


def load_trades():
    if not DB_PATH.exists():
        return (0, 0.0, 0.0, 0.0)
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='trades'")
    if cur.fetchone() is None:
        conn.close()
        return (0, 0.0, 0.0, 0.0)
    cur.execute("SELECT COUNT(*), COALESCE(SUM(profit_loss),0) FROM trades")
    count, total = cur.fetchone()
    cur.execute("SELECT COALESCE(SUM(profit_loss),0) FROM trades WHERE profit_loss > 0")
    win_sum = cur.fetchone()[0]
    cur.execute("SELECT COALESCE(SUM(profit_loss),0) FROM trades WHERE profit_loss <= 0")
    loss_sum = cur.fetchone()[0]
    conn.close()
    return (count or 0, float(total or 0.0), float(win_sum or 0.0), float(loss_sum or 0.0))


def main():
    prices = load_last_prices()
    positions = load_positions()
    trades_count, total_pnl, win_sum, loss_sum = load_trades()

    print("REALIZED_PNL")
    print(f"- trades={trades_count} total_pnl={total_pnl} wins_sum={win_sum} losses_sum={loss_sum}")

    print("OPEN_POSITIONS")
    if not positions:
        print("- none")
    else:
        for sym, qty, avg_entry, ptype, target, stop, strat in positions:
            qty = float(qty or 0)
            avg_entry = float(avg_entry or 0)
            last_price = prices.get(sym)
            if last_price and qty > 0 and avg_entry > 0:
                if ptype == "SHORT":
                    upnl = (avg_entry - last_price) * qty
                else:
                    upnl = (last_price - avg_entry) * qty
                upnl_str = f"{upnl:.8f}"
            else:
                upnl_str = "n/a"
            print(
                f"- {sym} qty={qty} avg_entry={avg_entry} "
                f"last_price={last_price if last_price is not None else 'n/a'} "
                f"unrealized_pnl={upnl_str} strategy={strat}"
            )


if __name__ == "__main__":
    main()
