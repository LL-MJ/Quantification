# -*- coding: utf-8 -*-
"""ETF 单位净值（单位净值）数据模块：拉取并缓存到本地 CSV。

用途：ETF 折价率轮动策略需要"开盘价 / 前一日单位净值"计算折溢价。
单位净值 = 基金公司每日公布的官方净值（收盘后公布），东财天天基金提供历史值。

数据源：akshare.fund_open_fund_info_em(symbol=代码, indicator="单位净值走势")
缓存文件：data/nav_{code}.csv
"""
import os
import time

import pandas as pd

from config import DATA_DIR


def _nav_path(code: str) -> str:
    """单位净值缓存文件路径。"""
    return os.path.join(DATA_DIR, f"nav_{code}.csv")


def get_unit_nav(code: str, force: bool = False) -> pd.DataFrame:
    """获取某只 ETF 的单位净值历史，返回 DataFrame(date, nav) 按日期升序。

    优先读本地缓存；缓存缺失或落后超过 1 天时重新下载全量。
    """
    os.makedirs(DATA_DIR, exist_ok=True)
    path = _nav_path(code)
    today = pd.Timestamp.today().normalize()

    if os.path.exists(path) and not force:
        df = pd.read_csv(path, parse_dates=["date"])
        if not df.empty and df["date"].max().normalize() >= today - pd.Timedelta(days=1):
            return df

    import akshare as ak
    raw = ak.fund_open_fund_info_em(symbol=str(code), indicator="单位净值走势")
    if raw is None or raw.empty:
        raise RuntimeError(f"{code} 单位净值没有返回数据")

    # 原始列：净值日期 / 单位净值 / 日增长率
    df = raw.rename(columns={"净值日期": "date", "单位净值": "nav"})[["date", "nav"]].copy()
    df["date"] = pd.to_datetime(df["date"])
    df["nav"] = pd.to_numeric(
        df["nav"].astype(str).str.replace(",", ""), errors="coerce"
    )
    df = df.dropna(subset=["nav"]).sort_values("date").reset_index(drop=True)
    if df.empty:
        raise RuntimeError(f"{code} 单位净值全部为空")

    df.to_csv(path, index=False, encoding="utf-8-sig")
    time.sleep(0.2)  # 温和限速
    return df
