# -*- coding: utf-8 -*-
"""策略模块：动量计算与目标持仓选择。

动量轮动核心思想：
  买入"最近涨得最好"的资产，定期轮换。
  上涨趋势延续时吃趋势，普跌时自动躲进防守资产或空仓。
"""
import pandas as pd

from config import ETF_POOL, HOLD_TOP_N, MIN_MOMENTUM, MOMENTUM_WINDOW


def calc_momentum(close: pd.Series, window: int = MOMENTUM_WINDOW) -> float:
    """计算最近 window 个交易日的收益率（动量）。

    数据不足 window+1 个交易日时返回 NaN（样本太少，不做判断）。
    """
    if len(close) < window + 1:
        return float("nan")
    return close.iloc[-1] / close.iloc[-1 - window] - 1.0


def select_targets(data: dict):
    """按动量从高到低对 ETF 池排序，选出目标持仓。

    参数:
        data: {代码: 日线DataFrame}
    返回:
        (排名列表, 目标持仓列表)
        每个元素为 {"code", "name", "kind", "momentum"}
    """
    ranked = []
    for code, name, kind in ETF_POOL:
        if code not in data:
            continue
        df = data[code]
        if len(df) < MOMENTUM_WINDOW + 1:
            continue
        mom = calc_momentum(df["close"])
        if pd.isna(mom):
            continue
        ranked.append({
            "code": code, "name": name, "kind": kind, "momentum": float(mom),
        })

    # 动量从高到低排序
    ranked.sort(key=lambda x: x["momentum"], reverse=True)

    # 过滤掉动量不达标的，再取前 N
    eligible = [r for r in ranked if r["momentum"] >= MIN_MOMENTUM]
    return ranked, eligible[:HOLD_TOP_N]
