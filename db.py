# -*- coding: utf-8 -*-
"""数据库模块：用 SQLite 保存回测结果、历史订单和当前持仓。

前端（server.py）通过这里读取数据来展示。
数据文件为项目根目录下的 quant.db，首次运行自动创建。
"""
import json
import os
import sqlite3
from datetime import datetime

from config import AVAILABLE_ETFS, DB_FILE

# 代码 -> 名称 映射，写订单时补全名称（用完整候选池，覆盖用户自定义选择）
_CODE_NAMES = {code: name for code, name, _ in AVAILABLE_ETFS}


def get_conn() -> sqlite3.Connection:
    """打开数据库连接（每次调用新建，用完即关）。"""
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    """建表（已存在则跳过）。"""
    with get_conn() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS backtests (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            params     TEXT NOT NULL,          -- 策略参数 JSON
            start_date TEXT,
            end_date   TEXT,
            total_return REAL,
            annual_return REAL,
            max_drawdown REAL,
            volatility REAL
        );

        CREATE TABLE IF NOT EXISTS nav_history (
            backtest_id INTEGER NOT NULL,
            date        TEXT NOT NULL,
            nav         REAL NOT NULL,          -- 策略净值（初始资金=1 份）
            bench       REAL NOT NULL,          -- 基准净值
            PRIMARY KEY (backtest_id, date)
        );

        CREATE TABLE IF NOT EXISTS trades (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            source      TEXT NOT NULL,          -- 'backtest' 回测 | 'live' 实盘
            backtest_id INTEGER,                -- 回测来源时关联的回测 id
            date        TEXT NOT NULL,
            action      TEXT NOT NULL,          -- '买入' | '卖出'
            code        TEXT NOT NULL,
            name        TEXT,
            price       REAL,
            shares      INTEGER,
            note        TEXT
        );

        CREATE TABLE IF NOT EXISTS positions (
            code       TEXT PRIMARY KEY,
            name       TEXT,
            shares     INTEGER,
            updated_at TEXT
        );

        CREATE TABLE IF NOT EXISTS strategies (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            name       TEXT NOT NULL,
            params     TEXT NOT NULL,          -- 策略参数 JSON
            created_at TEXT NOT NULL
        );
        """)


# ==================== 回测结果 ====================

def save_backtest(result, trades, params: dict, stats: dict) -> int:
    """保存一次回测结果，返回回测 id。

    参数:
        result: 净值表 DataFrame（列 nav / bench，索引为日期）
        trades: [(date, action, code), ...]
        params: 策略参数 dict
        stats:  {total_return, annual_return, max_drawdown, volatility}
    """
    init_db()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO backtests
               (created_at, params, start_date, end_date,
                total_return, annual_return, max_drawdown, volatility)
               VALUES (?,?,?,?,?,?,?,?)""",
            (now, json.dumps(params, ensure_ascii=False),
             result.index[0].strftime("%Y-%m-%d"),
             result.index[-1].strftime("%Y-%m-%d"),
             stats.get("total_return"), stats.get("annual_return"),
             stats.get("max_drawdown"), stats.get("volatility")),
        )
        bid = cur.lastrowid

        # 净值序列
        conn.executemany(
            "INSERT OR REPLACE INTO nav_history (backtest_id, date, nav, bench) VALUES (?,?,?,?)",
            [(bid, d.strftime("%Y-%m-%d"), float(row.nav), float(row.bench))
             for d, row in result.iterrows()],
        )

        # 交易记录
        conn.executemany(
            """INSERT INTO trades (source, backtest_id, date, action, code, name)
               VALUES ('backtest', ?, ?, ?, ?, ?)""",
            [(bid, d.strftime("%Y-%m-%d"), action, code, _CODE_NAMES.get(code))
             for d, action, code in trades],
        )
    return bid


def list_backtests() -> list:
    """返回回测列表（按时间倒序），含每笔的交易数。"""
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT b.*, COUNT(t.id) AS trade_count
               FROM backtests b LEFT JOIN trades t ON t.backtest_id = b.id
               GROUP BY b.id ORDER BY b.id DESC"""
        ).fetchall()
    return [dict(r) for r in rows]


def get_backtest(bid: int) -> dict:
    """返回单个回测的完整数据：基本信息 + 净值序列 + 交易记录。"""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM backtests WHERE id = ?", (bid,)).fetchone()
        if row is None:
            return None
        nav = conn.execute(
            "SELECT date, nav, bench FROM nav_history WHERE backtest_id = ? ORDER BY date",
            (bid,),
        ).fetchall()
        trades = conn.execute(
            "SELECT date, action, code, name FROM trades "
            "WHERE backtest_id = ? ORDER BY date",
            (bid,),
        ).fetchall()
    return {
        "id": row["id"],
        "created_at": row["created_at"],
        "params": json.loads(row["params"]),
        "start_date": row["start_date"],
        "end_date": row["end_date"],
        "stats": {
            "total_return": row["total_return"],
            "annual_return": row["annual_return"],
            "max_drawdown": row["max_drawdown"],
            "volatility": row["volatility"],
        },
        "nav": [{"date": r["date"], "nav": r["nav"], "bench": r["bench"]} for r in nav],
        "trades": [dict(r) for r in trades],
    }


# ==================== 实盘订单与持仓 ====================

def record_live_trades(trades) -> None:
    """记录实盘手动订单。

    参数: trades: [(date, action, code), ...]
    """
    init_db()
    with get_conn() as conn:
        conn.executemany(
            """INSERT INTO trades (source, date, action, code, name, note)
               VALUES ('live', ?, ?, ?, ?, '手动执行')""",
            [(d, action, code, _CODE_NAMES.get(code)) for d, action, code in trades],
        )


def list_trades(source: str = "all", limit: int = 500) -> list:
    """查询订单记录。

    source: 'all' | 'live' | 'backtest'
    """
    init_db()
    with get_conn() as conn:
        if source == "all":
            rows = conn.execute(
                "SELECT * FROM trades ORDER BY date DESC, id DESC LIMIT ?", (limit,)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM trades WHERE source = ? ORDER BY date DESC, id DESC LIMIT ?",
                (source, limit),
            ).fetchall()
    return [dict(r) for r in rows]


def sync_positions(holdings: list) -> None:
    """用目标持仓整体替换当前持仓表。

    参数: holdings: [{"code": "510300", "name": "沪深300", "shares": None}, ...]
    """
    init_db()
    now = datetime.now().strftime("%Y-%m-%d")
    with get_conn() as conn:
        conn.execute("DELETE FROM positions")
        conn.executemany(
            "INSERT INTO positions (code, name, shares, updated_at) VALUES (?,?,?,?)",
            [(h["code"], h.get("name"), h.get("shares"), now) for h in holdings],
        )


def get_positions() -> list:
    """返回当前持仓。"""
    init_db()
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM positions ORDER BY code").fetchall()
    return [dict(r) for r in rows]


# ==================== 回测删除 ====================

def delete_backtest(bid: int) -> bool:
    """删除一个回测及其净值、交易记录。"""
    init_db()
    with get_conn() as conn:
        conn.execute("DELETE FROM nav_history WHERE backtest_id = ?", (bid,))
        conn.execute("DELETE FROM trades WHERE backtest_id = ?", (bid,))
        cur = conn.execute("DELETE FROM backtests WHERE id = ?", (bid,))
    return cur.rowcount > 0


# ==================== 策略预设 ====================

def save_strategy(name: str, params: dict) -> int:
    """保存一个策略预设，返回预设 id。"""
    init_db()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO strategies (name, params, created_at) VALUES (?,?,?)",
            (name, json.dumps(params, ensure_ascii=False), now),
        )
    return cur.lastrowid


def list_strategies() -> list:
    """返回所有策略预设（按时间倒序）。"""
    init_db()
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM strategies ORDER BY id DESC").fetchall()
    return [dict(r) for r in rows]


def get_strategy(sid: int) -> dict:
    """返回单个策略预设。"""
    init_db()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM strategies WHERE id = ?", (sid,)).fetchone()
    if row is None:
        return None
    d = dict(row)
    d["params"] = json.loads(d["params"])
    return d


def delete_strategy(sid: int) -> bool:
    """删除一个策略预设。"""
    init_db()
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM strategies WHERE id = ?", (sid,))
    return cur.rowcount > 0
