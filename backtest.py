# -*- coding: utf-8 -*-
"""历史回测：在本地行情数据上回测 ETF 动量轮动策略。

用法: python backtest.py
首次运行会自动下载 ETF 池的行情数据（之后走本地缓存）。

输出: 策略 vs 基准（沪深300买入持有）的 总收益 / 年化 / 最大回撤 / 年化波动，
      并保存净值曲线到 backtest_result.png。
"""
import pandas as pd

from config import (BENCHMARK_CODE, COMMISSION_RATE, HOLD_TOP_N,
                    INITIAL_CAPITAL, MIN_COMMISSION, MIN_MOMENTUM,
                    MOMENTUM_WINDOW, REBALANCE_EVERY, SLIPPAGE_RATE)
from data import load_all


def trade_cost(amount: float) -> float:
    """一次成交金额 amount 的总成本 = 佣金（有最低5元）+ 滑点。"""
    commission = max(amount * COMMISSION_RATE, MIN_COMMISSION)
    return commission + amount * SLIPPAGE_RATE


def backtest(data: dict):
    """逐日回测，返回 (净值表, 交易记录)。

    净值表: 列 nav=策略净值, bench=基准净值（初始资金=1 份）
    """
    all_dates = sorted({d for df in data.values() for d in df["date"]})
    # 收盘价矩阵：行=交易日，列=ETF代码，缺失日期向前填充（防个别 ETF 停牌）
    close_matrix = pd.DataFrame({
        code: df.set_index("date")["close"] for code, df in data.items()
    }).reindex(all_dates).ffill()

    cash = float(INITIAL_CAPITAL)
    holdings = {}  # code -> 股数
    trades = []
    rebalances = 0
    nav_records = []

    for i, d in enumerate(all_dates):
        # 每个调仓日（i % REBALANCE_EVERY == 0）且已有足够历史时调仓
        if i % REBALANCE_EVERY == 0 and i >= MOMENTUM_WINDOW:
            rebalances += 1
            # 1) 计算各标的动量并排序
            scored = []
            for code in close_matrix.columns:
                hist = close_matrix[code].loc[:d]
                if len(hist) < MOMENTUM_WINDOW + 1:
                    continue
                mom = hist.iloc[-1] / hist.iloc[-1 - MOMENTUM_WINDOW] - 1.0
                scored.append((code, mom))
            scored.sort(key=lambda x: x[1], reverse=True)
            targets = [c for c, m in scored if m >= MIN_MOMENTUM][:HOLD_TOP_N]

            # 2) 卖出：不在目标中的全部清掉
            for code in list(holdings):
                if code not in targets:
                    price = close_matrix.loc[d, code]
                    amount = holdings[code] * price
                    cash += amount - trade_cost(amount)
                    trades.append((d, "卖出", code))
                    del holdings[code]

            # 3) 买入：目标中未持有的，等权分配可用现金
            to_buy = [c for c in targets if c not in holdings]
            if to_buy and cash > 0:
                budget = cash / len(to_buy)
                for code in to_buy:
                    price = close_matrix.loc[d, code]
                    cost = trade_cost(budget)
                    shares = int((budget - cost) / price)
                    if shares > 0:
                        holdings[code] = shares
                        cash -= shares * price + trade_cost(shares * price)
                        trades.append((d, "买入", code))

        # 每日净值 = 现金 + 持仓市值
        nav = cash + sum(shares * close_matrix.loc[d, c] for c, shares in holdings.items())
        nav_records.append({"date": d, "nav": nav})

    result = pd.DataFrame(nav_records).set_index("date")
    bench = close_matrix[BENCHMARK_CODE].reindex(result.index).ffill()
    result["bench"] = bench / bench.iloc[0] * INITIAL_CAPITAL
    return result, trades, rebalances


def report(result: pd.DataFrame, trades: list, rebalances: int) -> None:
    """打印回测统计。"""
    years = (result.index[-1] - result.index[0]).days / 365.25
    print(f"\n回测区间: {result.index[0].date()} ~ {result.index[-1].date()}  ({years:.2f} 年)")
    print(f"调仓次数: {rebalances}   交易笔数: {len(trades)}")
    print("-" * 66)

    def summarize(name: str, s: pd.Series) -> None:
        total = s.iloc[-1] / s.iloc[0] - 1
        ann = (1 + total) ** (1 / years) - 1 if years > 0 else 0.0
        max_dd = (s / s.cummax() - 1).min()
        vol = s.pct_change().std() * (252 ** 0.5)
        print(f"{name:<8} 总收益 {total:>8.2%}  年化 {ann:>8.2%}  "
              f"最大回撤 {max_dd:>8.2%}  年化波动 {vol:>6.2%}")

    summarize("策略", result["nav"])
    summarize("基准", result["bench"])


def plot(result: pd.DataFrame, out: str = "backtest_result.png") -> None:
    """画净值曲线（未安装 matplotlib 时跳过）。"""
    try:
        import matplotlib
        matplotlib.use("Agg")  # 无界面后端，直接存文件
        import matplotlib.pyplot as plt
    except ImportError:
        print("\n未安装 matplotlib，跳过画图（可选: pip install matplotlib）")
        return

    fig, ax = plt.subplots(figsize=(11, 5))
    ax.plot(result.index, result["nav"] / INITIAL_CAPITAL, label="动量轮动", lw=1.6)
    ax.plot(result.index, result["bench"] / INITIAL_CAPITAL,
            label="基准（买入持有）", lw=1.2, alpha=0.75)
    ax.set_title("ETF 动量轮动 · 回测净值")
    ax.set_ylabel("净值（初始 = 1）")
    ax.legend()
    ax.grid(alpha=0.3)
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(out, dpi=130)
    print(f"\n净值曲线已保存: {out}")


def main() -> None:
    print("=" * 60)
    print("ETF 动量轮动 · 历史回测")
    print("=" * 60)
    data = load_all()
    if not data:
        return
    result, trades, rebalances = backtest(data)
    report(result, trades, rebalances)
    plot(result)


if __name__ == "__main__":
    main()
