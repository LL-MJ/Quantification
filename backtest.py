# -*- coding: utf-8 -*-
"""历史回测：在本地行情数据上回测 ETF 动量轮动策略。

命令行用法: python backtest.py  （用默认参数回测一次并入库）
前端 server.py 会调用 run_backtest(params) 传入自定义参数。
"""
import pandas as pd

from config import default_params
import db
from data import load_all


def trade_cost(amount: float, params: dict) -> float:
    """一次成交金额 amount 的总成本 = 佣金（有最低5元）+ 滑点。"""
    commission = max(amount * params["commission_rate"], params["min_commission"])
    return commission + amount * params["slippage_rate"]


def backtest(data: dict, params: dict):
    """逐日回测，返回 (净值表, 交易记录, 调仓次数)。

    参数:
        data:   {代码: 日线DataFrame}
        params: 策略参数 dict（见 config.default_params()）
    返回:
        净值表 DataFrame：列 nav=策略净值, bench=基准净值
    """
    window = params["momentum_window"]
    hold_top_n = params["hold_top_n"]
    min_momentum = params["min_momentum"]
    rebalance_every = params["rebalance_every"]
    initial_capital = float(params["initial_capital"])
    benchmark_code = params["benchmark_code"]

    all_dates = sorted({d for df in data.values() for d in df["date"]})
    # 收盘价矩阵：行=交易日，列=ETF代码，缺失日期向前填充（防个别 ETF 停牌）
    close_matrix = pd.DataFrame({
        code: df.set_index("date")["close"] for code, df in data.items()
    }).reindex(all_dates).ffill()

    cash = initial_capital
    holdings = {}  # code -> 股数
    trades = []
    rebalances = 0
    nav_records = []

    for i, d in enumerate(all_dates):
        # 每个调仓日（i % rebalance_every == 0）且已有足够历史时调仓
        if i % rebalance_every == 0 and i >= window:
            rebalances += 1
            # 1) 计算各标的动量并排序
            scored = []
            for code in close_matrix.columns:
                hist = close_matrix[code].loc[:d]
                if len(hist) < window + 1:
                    continue
                mom = hist.iloc[-1] / hist.iloc[-1 - window] - 1.0
                scored.append((code, mom))
            scored.sort(key=lambda x: x[1], reverse=True)
            targets = [c for c, m in scored if m >= min_momentum][:hold_top_n]

            # 2) 卖出：不在目标中的全部清掉
            for code in list(holdings):
                if code not in targets:
                    price = close_matrix.loc[d, code]
                    amount = holdings[code] * price
                    cash += amount - trade_cost(amount, params)
                    trades.append((d, "卖出", code))
                    del holdings[code]

            # 3) 买入：目标中未持有的，等权分配可用现金
            to_buy = [c for c in targets if c not in holdings]
            if to_buy and cash > 0:
                budget = cash / len(to_buy)
                for code in to_buy:
                    price = close_matrix.loc[d, code]
                    cost = trade_cost(budget, params)
                    shares = int((budget - cost) / price)
                    if shares > 0:
                        holdings[code] = shares
                        cash -= shares * price + trade_cost(shares * price, params)
                        trades.append((d, "买入", code))

        # 每日净值 = 现金 + 持仓市值
        nav = cash + sum(shares * close_matrix.loc[d, c] for c, shares in holdings.items())
        nav_records.append({"date": d, "nav": nav})

    result = pd.DataFrame(nav_records).set_index("date")
    # 基准：买入持有，用基准代码的收盘价；基准代码可能不在策略池里
    if benchmark_code in close_matrix.columns:
        bench = close_matrix[benchmark_code].reindex(result.index).ffill()
        result["bench"] = bench / bench.iloc[0] * initial_capital
    else:
        # 基准缺失时退化为固定资金（不增长），避免报错
        result["bench"] = initial_capital
    return result, trades, rebalances


def compute_stats(result: pd.DataFrame) -> dict:
    """从净值表计算统计指标。"""
    years = (result.index[-1] - result.index[0]).days / 365.25
    nav = result["nav"]
    return {
        "total_return": float(nav.iloc[-1] / nav.iloc[0] - 1),
        "annual_return": float((nav.iloc[-1] / nav.iloc[0]) ** (1 / years) - 1) if years > 0 else 0.0,
        "max_drawdown": float((nav / nav.cummax() - 1).min()),
        "volatility": float(nav.pct_change().std() * (252 ** 0.5)),
    }


def report(result: pd.DataFrame, trades: list, rebalances: int) -> dict:
    """打印回测统计，并返回统计指标 dict。"""
    years = (result.index[-1] - result.index[0]).days / 365.25
    print(f"\n回测区间: {result.index[0].date()} ~ {result.index[-1].date()}  ({years:.2f} 年)")
    print(f"调仓次数: {rebalances}   交易笔数: {len(trades)}")
    print("-" * 66)

    stats = compute_stats(result)

    def summarize(name: str, s: pd.Series) -> None:
        total = s.iloc[-1] / s.iloc[0] - 1
        ann = (1 + total) ** (1 / years) - 1 if years > 0 else 0.0
        max_dd = (s / s.cummax() - 1).min()
        vol = s.pct_change().std() * (252 ** 0.5)
        print(f"{name:<8} 总收益 {total:>8.2%}  年化 {ann:>8.2%}  "
              f"最大回撤 {max_dd:>8.2%}  年化波动 {vol:>6.2%}")

    summarize("策略", result["nav"])
    summarize("基准", result["bench"])
    return stats


def run_backtest(params: dict, force_refresh: bool = False) -> int:
    """按给定参数执行一次完整回测并保存到数据库，返回回测 id。

    这是前端"开始回测"按钮调用的入口。
    数据缺失时会自动下载（首次较慢），之后走本地缓存。
    """
    etf_pool = params["etf_pool"]
    # 需要数据的代码 = 策略池 + 基准（基准可能不在池里）
    codes_needed = [c for c, _, _ in etf_pool]
    if params.get("benchmark_code") and params["benchmark_code"] not in codes_needed:
        codes_needed.append(params["benchmark_code"])
    # 补全名称，供 load_all 打印
    from config import AVAILABLE_ETFS
    name_map = {c: (n, k) for c, n, k in AVAILABLE_ETFS}
    full_pool = [(c, name_map.get(c, (c, "equity"))[0], name_map.get(c, (c, "equity"))[1])
                 for c in codes_needed]

    data = load_all(force=force_refresh, etf_pool=full_pool)
    if not data:
        raise RuntimeError("没有可用数据，请检查网络或 akshare 安装")

    result, trades, rebalances = backtest(data, params)
    stats = compute_stats(result)
    bid = db.save_backtest(result, trades, params, stats)
    return bid


def plot(result: pd.DataFrame, out: str = "backtest_result.png") -> None:
    """画净值曲线（未安装 matplotlib 时跳过）。"""
    try:
        import matplotlib
        matplotlib.use("Agg")  # 无界面后端，直接存文件
        import matplotlib.pyplot as plt
    except ImportError:
        print("\n未安装 matplotlib，跳过画图（可选: pip install matplotlib）")
        return

    initial = float(result["nav"].iloc[0])
    fig, ax = plt.subplots(figsize=(11, 5))
    ax.plot(result.index, result["nav"] / initial, label="动量轮动", lw=1.6)
    ax.plot(result.index, result["bench"] / initial,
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
    params = default_params()
    bid = run_backtest(params)
    print(f"\n回测结果已保存到数据库 (回测 #{bid})")
    print("在浏览器查看: 运行  python server.py  然后打开 http://127.0.0.1:8000")


if __name__ == "__main__":
    main()
