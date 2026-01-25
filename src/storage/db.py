import json
import os
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import (
    Column,
    DateTime,
    Float,
    Integer,
    String,
    Text,
    create_engine,
    func,
)
from sqlalchemy.orm import declarative_base, sessionmaker

Base = declarative_base()


class Position(Base):
    __tablename__ = "positions"
    symbol = Column(String(32), primary_key=True)
    quantity = Column(Float, nullable=False, default=0.0)
    avg_entry_price = Column(Float, nullable=True)
    position_type = Column(String(16), nullable=False, default="LONG")
    entry_time = Column(DateTime, nullable=True)
    target_price = Column(Float, nullable=True)
    stop_loss_price = Column(Float, nullable=True)
    strategy_name = Column(String(128), nullable=True)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class OrderRecord(Base):
    __tablename__ = "orders"
    id = Column(Integer, primary_key=True, autoincrement=True)
    order_id = Column(String(64), nullable=True)
    client_order_id = Column(String(64), nullable=True)
    symbol = Column(String(32), nullable=False)
    side = Column(String(8), nullable=False)
    status = Column(String(32), nullable=True)
    executed_qty = Column(Float, nullable=True)
    avg_price = Column(Float, nullable=True)
    order_time = Column(DateTime, nullable=True)
    update_time = Column(DateTime, nullable=True)
    raw_json = Column(Text, nullable=True)
    intent_json = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class TradeRecord(Base):
    __tablename__ = "trades"
    trade_id = Column(String(64), primary_key=True)
    symbol = Column(String(32), nullable=False)
    position_type = Column(String(16), nullable=False)
    status = Column(String(16), nullable=False, default="CLOSED")
    entry_time = Column(DateTime, nullable=True)
    entry_price = Column(Float, nullable=True)
    exit_time = Column(DateTime, nullable=True)
    exit_price = Column(Float, nullable=True)
    quantity = Column(Float, nullable=False)
    profit_loss = Column(Float, nullable=False, default=0.0)
    strategy_name = Column(String(128), nullable=True)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class Storage:
    def __init__(self, app_config: Dict[str, Any]):
        self.app_config = app_config or {}
        self.database_url = os.getenv("DATABASE_URL") or self.app_config.get("app", {}).get(
            "database_url",
            "sqlite:///workdir_day_trader/trading.db",
        )
        self.engine = self._create_engine(self.database_url)
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False, future=True)
        self._init_schema()

    def _create_engine(self, database_url: str):
        if database_url.startswith("sqlite:///"):
            db_path = database_url.replace("sqlite:///", "")
            db_dir = os.path.dirname(db_path)
            if db_dir and not os.path.exists(db_dir):
                os.makedirs(db_dir, exist_ok=True)
            return create_engine(database_url, future=True, connect_args={"check_same_thread": False})
        return create_engine(database_url, future=True, pool_pre_ping=True)

    def _init_schema(self):
        Base.metadata.create_all(self.engine)

    def upsert_position(self, position: Dict[str, Any]):
        with self.Session() as session:
            symbol = position.get("symbol")
            if not symbol:
                return
            record = session.get(Position, symbol)
            if record is None:
                record = Position(symbol=symbol)
                session.add(record)
            record.quantity = float(position.get("quantity", record.quantity or 0.0))
            record.avg_entry_price = position.get("avg_entry_price")
            record.position_type = position.get("position_type", record.position_type or "LONG")
            record.entry_time = self._to_datetime(position.get("entry_time"))
            record.target_price = position.get("target_price")
            record.stop_loss_price = position.get("stop_loss_price")
            record.strategy_name = position.get("strategy_name")
            record.updated_at = datetime.utcnow()
            session.commit()

    def delete_position(self, symbol: str):
        with self.Session() as session:
            record = session.get(Position, symbol)
            if record:
                session.delete(record)
                session.commit()

    def load_positions(self) -> Dict[str, Dict[str, Any]]:
        with self.Session() as session:
            rows = session.query(Position).all()
        positions: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            positions[row.symbol] = {
                "symbol": row.symbol,
                "quantity": row.quantity,
                "avg_entry_price": row.avg_entry_price,
                "position_type": row.position_type,
                "entry_time": row.entry_time,
                "target_price": row.target_price,
                "stop_loss_price": row.stop_loss_price,
                "strategy_name": row.strategy_name,
            }
        return positions

    def record_order(self, order_info: Dict[str, Any], intent: Optional[Dict[str, Any]] = None):
        with self.Session() as session:
            record = OrderRecord(
                order_id=str(order_info.get("orderId")) if order_info else None,
                client_order_id=order_info.get("clientOrderId") if order_info else None,
                symbol=order_info.get("symbol") if order_info else None,
                side=order_info.get("side") if order_info else None,
                status=order_info.get("status") if order_info else None,
                executed_qty=float(order_info.get("executedQty", 0)) if order_info else None,
                avg_price=float(order_info.get("avgPrice", 0)) if order_info else None,
                order_time=self._to_datetime(order_info.get("orderTime")) if order_info else None,
                update_time=self._to_datetime(order_info.get("updateTime")) if order_info else None,
                raw_json=json.dumps(order_info) if order_info else None,
                intent_json=json.dumps(intent) if intent else None,
            )
            session.add(record)
            session.commit()

    def record_trade(self, trade_details: Dict[str, Any]):
        with self.Session() as session:
            trade_id = trade_details.get("trade_id")
            if not trade_id:
                return
            record = TradeRecord(
                trade_id=trade_id,
                symbol=trade_details.get("symbol"),
                position_type=trade_details.get("position_type", "LONG"),
                status=trade_details.get("status", "CLOSED"),
                entry_time=self._to_datetime(trade_details.get("entry_time")),
                entry_price=trade_details.get("entry_price"),
                exit_time=self._to_datetime(trade_details.get("exit_time")),
                exit_price=trade_details.get("exit_price"),
                quantity=trade_details.get("quantity", 0.0),
                profit_loss=trade_details.get("profit_loss", 0.0),
                strategy_name=trade_details.get("strategy_name"),
                notes=trade_details.get("notes"),
            )
            session.add(record)
            session.commit()

    def load_closed_trades(self) -> List[Dict[str, Any]]:
        with self.Session() as session:
            rows = session.query(TradeRecord).all()
        trades: List[Dict[str, Any]] = []
        for row in rows:
            trades.append(
                {
                    "trade_id": row.trade_id,
                    "symbol": row.symbol,
                    "position_type": row.position_type,
                    "status": row.status,
                    "entry_time": row.entry_time,
                    "entry_price": row.entry_price,
                    "exit_time": row.exit_time,
                    "exit_price": row.exit_price,
                    "quantity": row.quantity,
                    "profit_loss": row.profit_loss,
                    "strategy_name": row.strategy_name,
                    "notes": row.notes,
                }
            )
        return trades

    def get_realized_pnl(self) -> float:
        with self.Session() as session:
            total = session.query(func.sum(TradeRecord.profit_loss)).scalar()
        return float(total or 0.0)

    def _to_datetime(self, value: Any) -> Optional[datetime]:
        if value is None:
            return None
        if isinstance(value, datetime):
            return value
        if isinstance(value, (int, float)):
            try:
                return datetime.utcfromtimestamp(float(value) / 1000.0)
            except Exception:
                return None
        if isinstance(value, str):
            try:
                return datetime.fromisoformat(value)
            except Exception:
                return None
        return None
