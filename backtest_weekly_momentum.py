# -*- coding: utf-8 -*-
"""日频观察、周度复核的 ETF 趋势动量策略回测。

收盘后用当天已知数据生成信号，并在下一个交易日开盘成交，避免
“用当天收盘价选股又按当天收盘成交”的前视偏差。

策略：
* 每天检查持仓是否跌破 60 日均线；触发则次日开盘退出。
* 只买入收盘价高于 60 日均线、20/60 日动量均为正、且流动性达标的 ETF。
* 每 5 个交易日复核一次；仅当挑战者综合动量明显更强时才替换持仓。
* 最多持有两只，未满足条件时保留现金。
"""
import argparse
import json

import pandas as pd

from config import ETF_POOL
from data import load_all


def trade_cost(amount: float, commission_rate: float, min_commission: float,
               slippage_rate: float) -> float:
    return max(amount * commission_rate, min_commission) + amount * slippage_rate


def run_backtest(data: dict, params: dict):
    closes = pd.DataFrame({c: df.set_index("date")["close"] for c, df in data.items()}).sort_index().ffill()
    opens = pd.DataFrame({c: df.set_index("date")["open"] for c, df in data.items()}).reindex(closes.index).ffill()
    amounts = pd.DataFrame({c: df.set_index("date")["amount"] for c, df in data.items()}).reindex(closes.index).ffill()
    dates = closes.index

    capital = params["capital"]
    cash, holdings, trades, rows = float(capital), {}, [], []
    pending = {"sell": set(), "buy": []}
    last_review = -params["review_every"]

    def signal(i: int):
        """用当日收盘数据生成次日开盘执行的订单。"""
        nonlocal last_review
        if i < params["long_window"]:
            return {"sell": set(), "buy": []}

        score, eligible = {}, []
        for code in closes.columns:
            hist = closes[code].iloc[:i + 1].dropna()
            if len(hist) < params["long_window"] + 1:
                continue
            price = hist.iloc[-1]
            mom_short = price / hist.iloc[-1 - params["short_window"]] - 1
            mom_long = price / hist.iloc[-1 - params["long_window"]] - 1
            trend = hist.iloc[-params["long_window"]:].mean()
            liquid = amounts.iloc[i][code] >= params["min_amount"]
            score[code] = 0.6 * mom_short + 0.4 * mom_long
            if liquid and price >= trend and mom_short > 0 and mom_long > 0:
                eligible.append(code)

        # 风险退出不等待周度复核。
        sell = {
            code for code in holdings
            if closes.iloc[i][code] < closes[code].iloc[max(0, i - params["exit_window"] + 1):i + 1].mean()
        }
        kept = [code for code in holdings if code not in sell]
        review_due = i - last_review >= params["review_every"]
        if review_due:
            last_review = i
            # 当天因风控退出的标的至少等到下次复核，不能卖出后立即买回。
            ranked = sorted((c for c in eligible if c not in sell), key=lambda c: score[c], reverse=True)
            # 已持仓只在挑战者至少强出阈值时才替换，减少震荡换手。
            desired = kept[:]
            for challenger in ranked:
                if challenger in desired:
                    continue
                if len(desired) < params["hold_top_n"]:
                    desired.append(challenger)
                    continue
                weakest = min(desired, key=lambda c: score.get(c, float("-inf")))
                if score[challenger] - score.get(weakest, float("-inf")) >= params["switch_threshold"]:
                    desired.remove(weakest)
                    sell.add(weakest)
                    desired.append(challenger)
            buy = [c for c in desired if c not in holdings]
        else:
            # 日常只补齐因风控退出留下的空位，不为小幅排名变化换仓。
            ranked = sorted((c for c in eligible if c not in sell), key=lambda c: score[c], reverse=True)
            buy = [c for c in ranked if c not in kept][:max(0, params["hold_top_n"] - len(kept))]
        return {"sell": sell, "buy": buy}

    for i, date in enumerate(dates):
        # 执行上一交易日收盘后生成的订单。
        for code in pending["sell"]:
            if code not in holdings or pd.isna(opens.iloc[i][code]):
                continue
            amount = holdings[code] * opens.iloc[i][code]
            cash += amount - trade_cost(amount, **params["cost"])
            trades.append((date, "卖出", code, holdings[code], float(opens.iloc[i][code])))
            del holdings[code]
        if pending["buy"]:
            budget = cash / len(pending["buy"])
            for code in pending["buy"]:
                price = opens.iloc[i][code]
                if pd.isna(price) or price <= 0:
                    continue
                shares = int(budget / price / 100) * 100
                amount = shares * price
                fee = trade_cost(amount, **params["cost"])
                while shares >= 100 and amount + fee > cash:
                    shares -= 100
                    amount = shares * price
                    fee = trade_cost(amount, **params["cost"])
                if shares:
                    cash -= amount + fee
                    holdings[code] = shares
                    trades.append((date, "买入", code, shares, float(price)))

        nav = cash + sum(shares * closes.iloc[i][code] for code, shares in holdings.items())
        rows.append({"date": date, "nav": nav, "cash": cash, "positions": ",".join(sorted(holdings))})
        pending = signal(i)

    result = pd.DataFrame(rows).set_index("date")
    bench = closes[params["benchmark_code"]].reindex(result.index).ffill()
    result["bench"] = bench / bench.iloc[0] * capital
    return result, trades


def stats(result: pd.DataFrame, trades: list) -> dict:
    nav = result["nav"]
    years = (result.index[-1] - result.index[0]).days / 365.25
    return {
        "start": str(result.index[0].date()), "end": str(result.index[-1].date()),
        "total_return": float(nav.iloc[-1] / nav.iloc[0] - 1),
        "annual_return": float((nav.iloc[-1] / nav.iloc[0]) ** (1 / years) - 1),
        "max_drawdown": float((nav / nav.cummax() - 1).min()),
        "volatility": float(nav.pct_change().std() * (252 ** .5)),
        "trades": len(trades), "final_value": float(nav.iloc[-1]),
    }


def main():
    parser = argparse.ArgumentParser(description="ETF 日频观察、周度复核趋势动量回测")
    parser.add_argument("--capital", type=float, default=10_000)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    params = {
        "capital": args.capital, "short_window": 20, "long_window": 60,
        "exit_window": 60, "review_every": 5, "hold_top_n": 2,
        "switch_threshold": .03, "min_amount": 50_000_000,
        "benchmark_code": "510300",
        "cost": {"commission_rate": .0005, "min_commission": 5., "slippage_rate": .0005},
    }
    data = load_all(force=args.refresh, etf_pool=ETF_POOL)
    result, trades = run_backtest(data, params)
    summary = stats(result, trades)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    result.to_csv("weekly_momentum_nav.csv", encoding="utf-8-sig")
    with open("weekly_momentum_report.json", "w", encoding="utf-8") as f:
        json.dump({"params": params, "stats": summary}, f, ensure_ascii=False, indent=2)
    print("已保存: weekly_momentum_nav.csv / weekly_momentum_report.json")


if __name__ == "__main__":
    main()
