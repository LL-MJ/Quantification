# -*- coding: utf-8 -*-
"""数据模块：用 akshare 下载 ETF 日线数据，并缓存到本地 CSV。

首次运行会自动下载 ETF 池中所有标的的历史行情（约几 MB），
之后每天运行只会增量拉取缺失的交易日，速度很快。
"""
import os
import socket
import time

import pandas as pd

from config import DATA_DIR, DATA_SOURCE, ETF_POOL, START_DATE

# ---------- 网络环境处理 ----------
# Windows 系统代理（如 Clash 的 127.0.0.1:7890）会被 requests 自动读取，
# 导致行情请求先经过本地代理；代理连不上或规则不对时就会报 ProxyError
# （"Unable to connect to proxy" / 502 Bad Gateway）。
# 国内行情接口应该直连，这里统一绕过系统代理：
os.environ.setdefault("NO_PROXY", "*")
os.environ.setdefault("no_proxy", "*")
try:
    import requests as _requests
    # 彻底关闭代理解析（requests 在 Windows 上还会读注册表里的系统代理）
    _requests.utils.getproxies = lambda: {}
except ImportError:
    pass

# 兜底超时：东财接口偶发黑名单/重置时，避免请求无限挂起
socket.setdefaulttimeout(20)

try:
    import akshare as ak
except ImportError:
    raise SystemExit(
        "未安装 akshare，请先执行: pip install -r requirements.txt"
    )


def _csv_path(code: str) -> str:
    """本地缓存文件路径。"""
    return os.path.join(DATA_DIR, f"{code}.csv")


def _fetch_etf_em(code: str, start: str, end: str) -> pd.DataFrame:
    """调用 akshare 拉取单只 ETF 的日线（前复权，东方财富）。"""
    df = ak.fund_etf_hist_em(
        symbol=code,
        period="daily",
        start_date=start,
        end_date=end,
        adjust="qfq",  # 前复权，消除分红除权造成的价格跳空
    )
    if df is None or df.empty:
        raise RuntimeError(f"{code} 没有返回数据")

    # akshare 返回中文列名，统一换成英文
    df = df.rename(columns={
        "日期": "date", "开盘": "open", "收盘": "close",
        "最高": "high", "最低": "low",
        "成交量": "volume", "成交额": "amount",
    })
    df = df[["date", "open", "close", "high", "low", "volume", "amount"]].copy()
    df["date"] = pd.to_datetime(df["date"])
    return df.sort_values("date").reset_index(drop=True)


def _sina_symbol(code) -> str:
    """510300 -> sh510300；159915 -> sz159915。"""
    code = str(code).zfill(6)  # 防御：代码可能被读成 int / 丢前导0
    return ("sh" if code.startswith(("5", "6")) else "sz") + code


def _fetch_etf_sina(code: str, start: str, end: str) -> pd.DataFrame:
    """备用数据源：新浪财经 ETF 日线（返回全量历史后按日期截取）。"""
    df = ak.fund_etf_hist_sina(symbol=_sina_symbol(code))
    if df is None or df.empty:
        raise RuntimeError(f"{code} 新浪没有返回数据")

    # 新浪直接返回英文列名（date/open/high/low/close/volume/amount）
    keep = [c for c in ["date", "open", "close", "high", "low", "volume", "amount"]
            if c in df.columns]
    df = df[keep].copy()
    df["date"] = pd.to_datetime(df["date"])
    lo, hi = pd.Timestamp(start), pd.Timestamp(end)
    df = df[(df["date"] >= lo) & (df["date"] <= hi)]
    return df.sort_values("date").reset_index(drop=True)


def _fetch_etf(code: str, start: str, end: str) -> pd.DataFrame:
    """拉取单只 ETF 的日线。

    DATA_SOURCE="auto" 时先试东财，失败自动降级到新浪；
    东财接口对本机网络不通（被代理拦截 / 被 WAF 重置）时，新浪可以正常使用。
    """
    if DATA_SOURCE in ("auto", "eastmoney"):
        try:
            return _fetch_etf_em(code, start, end)
        except Exception as e:
            if DATA_SOURCE == "eastmoney":
                raise
            print(f"    [降级] {code} 东财接口失败（{type(e).__name__}），改用新浪...")
    if DATA_SOURCE in ("auto", "sina"):
        return _fetch_etf_sina(code, start, end)
    raise RuntimeError(f"未知的数据源: {DATA_SOURCE!r}")


def get_daily(code: str, force: bool = False) -> pd.DataFrame:
    """获取某只 ETF 的日线数据。

    优先读本地缓存；缓存缺失或落后于今天时，自动下载/增量更新。
    force=True 时强制重新下载全量数据。
    """
    os.makedirs(DATA_DIR, exist_ok=True)
    path = _csv_path(code)
    today = pd.Timestamp.today().normalize()

    if os.path.exists(path) and not force:
        df = pd.read_csv(path, parse_dates=["date"])
        last_date = df["date"].max().date()
        # 缓存已包含昨天之前的数据（今天盘中数据当天不一定全）→ 直接用
        if last_date >= (today - pd.Timedelta(days=1)).date():
            return df
        # 增量更新缺失的日期
        start = (pd.Timestamp(last_date) + pd.Timedelta(days=1)).strftime("%Y%m%d")
        new = _fetch_etf(code, start, today.strftime("%Y%m%d"))
        if not new.empty:
            df = pd.concat([df, new], ignore_index=True).drop_duplicates("date")
            df = df.sort_values("date").reset_index(drop=True)
            df.to_csv(path, index=False, encoding="utf-8-sig")
        return df

    # 首次下载全量数据
    df = _fetch_etf(code, START_DATE, today.strftime("%Y%m%d"))
    df.to_csv(path, index=False, encoding="utf-8-sig")
    time.sleep(0.3)  # 温和限速，避免触发东财接口风控
    return df


def load_all(force: bool = False, etf_pool=None) -> dict:
    """加载 ETF 池中所有标的的日线数据，返回 {代码: DataFrame}。

    etf_pool: [(代码, 名称, 类别), ...]，None 时用 config.ETF_POOL。
    """
    if etf_pool is None:
        etf_pool = ETF_POOL
    result = {}
    for code, name, _kind in etf_pool:
        try:
            df = get_daily(code, force=force)
            result[code] = df
            print(f"[OK] {code} {name}  共 {len(df)} 个交易日")
        except Exception as e:
            print(f"[FAIL] {code} {name}: {e}")
    if not result:
        raise RuntimeError("没有获取到任何数据，请检查网络连接或稍后重试")
    return result
