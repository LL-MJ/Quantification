# -*- coding: utf-8 -*-
"""ETF 折价率轮动策略 · 本地独立回测

策略来源（聚宽）：
  - https://www.joinquant.com/post/17194  《年化64%的市值选股策略（有止损模块）》
  - https://www.joinquant.com/post/3549   《银行轮动（中、农、工、商）无止损，年化77%》
本地版按原文逻辑改写（去掉聚宽平台 API，改用 akshare 数据）：

  每日开盘前：
    1. 全市场 ETF 中，取"前一交易日成交额在 500万~2000万"的（原文刻意选小盘/冷门 ETF）；
    2. 用"今日开盘价 / 前一日单位净值 - 1"算折价率，只保留折价（<0）的；
    3. 选折价率最大（最便宜）的 1 只持有，其余全部卖出；无折价则空仓持币；
    4. 每天轮动，开盘价成交；费用：佣金万2.5、最低5元，固定滑点 0.001 元/份。

用法：
    python backtest_discount.py                     # 全市场回测（首次下载约10~20分钟）
    python backtest_discount.py --max-etfs 50       # 只测成交额前50只，快速验证
    python backtest_discount.py --start 20220101    # 自定义回测区间
    python backtest_discount.py --refresh           # 强制重新下载全部数据
输出：
    discount_backtest_nav.csv   逐日净值
    discount_backtest.png       净值曲线 + 回撤图
    discount_backtest_report.json  统计指标
"""
import argparse
import json
import os
import time
from datetime import datetime

import pandas as pd

import data as data_mod
import nav_data

# 本机网络东财 K 线接口不通（见 README / data.py），折价率回测统一走新浪数据源
data_mod.DATA_SOURCE = "sina"

# matplotlib 缓存放到工作区内（沙箱/权限不允许写用户目录 .matplotlib）
os.environ.setdefault("MPLCONFIGDIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".mplcache"))
os.makedirs(os.environ["MPLCONFIGDIR"], exist_ok=True)


# ============================================================
# 1. 数据准备
# ============================================================
def build_universe(min_amount: float = 5e6, max_amount: float = 2e7,
                   max_etfs: int = None, use_cache: bool = True) -> pd.DataFrame:
    """全市场 ETF 列表（东财实时快照），按当日成交额降序。

    返回 DataFrame(code, name, amount)。
    --max-etfs 快速模式：优先取"当前成交额已落在策略区间 [min_amount, max_amount]"
    的 ETF（这些才是真实候选），不够再从其余补足。
    """
    cache_path = os.path.join("data", "etf_universe.csv")
    if use_cache and os.path.exists(cache_path):
        age = time.time() - os.path.getmtime(cache_path)
        if age < 86400:  # 1 天内直接用快照
            df = pd.read_csv(cache_path)
            df["code"] = df["code"].astype(str).str.zfill(6)  # 防整数推断丢前导0
        else:
            df = _fetch_universe()
    else:
        df = _fetch_universe()
    if max_etfs:
        in_band = df[(df["amount"] >= min_amount) & (df["amount"] < max_amount)]
        rest = df[~df.index.isin(in_band.index)]
        picked = pd.concat([in_band, rest]).head(max_etfs)
        return picked.reset_index(drop=True)
    return df.reset_index(drop=True)


def _fetch_universe() -> pd.DataFrame:
    """拉取并缓存全市场 ETF 快照。"""
    import akshare as ak
    print("拉取全市场 ETF 列表 ...")
    spot = ak.fund_etf_spot_em()
    code_col, name_col = spot.columns[0], spot.columns[1]
    amt_col = [c for c in spot.columns if "成交额" in c]
    if not amt_col:
        raise RuntimeError("ETF 快照里找不到成交额列")
    df = spot[[code_col, name_col, amt_col[0]]].copy()
    df.columns = ["code", "name", "amount"]
    df["code"] = df["code"].astype(str).str.zfill(6)  # 保持 6 位字符串代码
    df["amount"] = pd.to_numeric(df["amount"], errors="coerce").fillna(0.0)
    df = df[df["amount"] >= 1e6].sort_values("amount", ascending=False)
    os.makedirs("data", exist_ok=True)
    cache_path = os.path.join("data", "etf_universe.csv")
    df.to_csv(cache_path, index=False, encoding="utf-8-sig")
    return df


def load_price(codes: list, refresh: bool = False) -> dict:
    """下载/读取 ETF 日线（date/open/high/low/close/volume/amount），返回 {代码: df}。"""
    result = {}
    total = len(codes)
    t0 = time.time()
    failed = 0
    for i, code in enumerate(codes, 1):
        try:
            result[code] = data_mod.get_daily(code, force=refresh)
        except Exception as e:
            failed += 1
            print(f"  [FAIL] {code}: {type(e).__name__}: {str(e)[:100]}")
        if i % 50 == 0 or i == total:
            el = time.time() - t0
            print(f"  日线 {i}/{total} ({failed}失败)  ({el:.0f}s, 平均 {el/i:.2f}s/只)")
    return result


def load_nav(codes: list, refresh: bool = False) -> dict:
    """下载/读取 ETF 单位净值历史，返回 {代码: DataFrame(date, nav)}。"""
    result = {}
    total = len(codes)
    t0 = time.time()
    failed = 0
    for i, code in enumerate(codes, 1):
        try:
            result[code] = nav_data.get_unit_nav(code, force=refresh)
        except Exception as e:
            failed += 1
            print(f"  [FAIL] {code} 净值: {type(e).__name__}: {str(e)[:100]}")
        if i % 50 == 0 or i == total:
            el = time.time() - t0
            print(f"  净值 {i}/{total} ({failed}失败)  ({el:.0f}s, 平均 {el/i:.2f}s/只)")
    return result


def load_benchmark(symbol: str = "sh000300") -> pd.DataFrame:
    """沪深300 指数日线（新浪），作为基准。"""
    import akshare as ak
    df = ak.stock_zh_index_daily(symbol=symbol)
    df = df[["date", "close"]].copy()
    df["date"] = pd.to_datetime(df["date"])
    return df.sort_values("date").reset_index(drop=True)


# ============================================================
# 2. 回测
# ============================================================
def backtest(price: dict, nav: dict, bench: pd.DataFrame, params: dict):
    """核心回测：每日轮动，开盘价成交。

    params: start, end, capital, amount_min, amount_max,
            commission_rate, min_commission, slippage, execution_delay_bps,
            nav_mode("prev"|"today"), max_discount
    """
    start = pd.Timestamp(params["start"])
    end = pd.Timestamp(params["end"])
    amount_min = params["amount_min"]
    amount_max = params["amount_max"]
    comm_rate = params["commission_rate"]
    min_comm = params["min_commission"]
    slippage = params["slippage"]  # 固定滑点：元/份
    # 9:25 得到最终开盘价后，实际只能在 9:30 连续竞价开始后下单。
    # 日线没有 9:30 成交价，因此用额外 bps 惩罚作为透明的执行代理。
    execution_delay = params.get("execution_delay_bps", 0.0) / 10_000
    nav_mode = params.get("nav_mode", "today")   # 用什么净值算折价率
    max_discount = params.get("max_discount", -0.10)  # 折价率下限（更负=异常数据）

    # 每只 ETF 的 date -> 行 索引
    px = {c: df.set_index("date").sort_index() for c, df in price.items()}
    nv = {c: df.set_index("date").sort_index() for c, df in nav.items()}

    # 主日历：所有交易日并集（截取回测区间）
    all_dates = sorted({d for df in px.values() for d in df.index})
    all_dates = [d for d in all_dates if start <= d <= end]

    cash = float(params["capital"])
    holdings = {}          # code -> 股数（最多 1 只，策略设计如此）
    records = []           # 逐日：日期/持仓/现金/总资产/折价率
    trades = []            # (date, 动作, code, 股数, 价格)

    def commission(amount: float) -> float:
        return max(amount * comm_rate, min_comm)

    def is_split_day(code, d) -> float:
        """份额折算检测：净值单日跳变 >10% 视为折算，返回折算比 nav_t/nav_{t-1}，否则 None。"""
        ns = nv.get(code)
        if ns is None:
            return None
        pos = ns.index.get_loc(d) if d in ns.index else None
        if pos is None or pos == 0:
            return None
        prev_d = ns.index[pos - 1]
        r = ns.at[d, "nav"] / ns.at[prev_d, "nav"]
        return r if abs(r - 1) > 0.10 and 0.1 < r < 10 else None

    for d in all_dates:
        # ---- 折算处理：持仓 ETF 若当日份额折算，先按比例调整股数 ----
        for code in list(holdings):
            r = is_split_day(code, d)
            if r is not None:
                holdings[code] = int(holdings[code] / r + 0.5)  # 1拆2: r=0.5 → 股数×2

        # ---- 信号：前一日成交额过滤 + 净值 + 今日开盘价 ----
        candidates = []  # (code, premium)
        for code, ps in px.items():
            if d not in ps.index:
                continue  # 今日无行情（停牌/未上市）→ 不可交易
            pos = ps.index.get_loc(d)
            if pos == 0:
                continue  # 没有"前一日"数据
            prev_d = ps.index[pos - 1]
            prev_row = ps.iloc[pos - 1]
            amt = prev_row.get("amount")
            if pd.isna(amt) or not (amount_min <= amt < amount_max):
                continue
            open_t = ps.at[d, "open"]
            if pd.isna(open_t) or open_t <= 0:
                continue
            ns = nv.get(code)
            if ns is None:
                continue
            # 净值取值：
            #   today = 当日净值（等价于盘中 IOPV 近似，无前视意义下最接近可交易折价；
            #            消除分红除权/份额折算造成的人为折价）
            #   prev  = 前一日官方净值（忠于原聚宽逻辑，但折算/除息日会算出假折价）
            if nav_mode == "today":
                if d not in ns.index:
                    continue
                nav_ref = ns.at[d, "nav"]
            else:
                if prev_d not in ns.index or is_split_day(code, d) is not None:
                    continue  # 折算日新旧单位不可比，跳过
                nav_ref = ns.at[prev_d, "nav"]
            if pd.isna(nav_ref) or nav_ref <= 0:
                continue
            premium = open_t / nav_ref - 1.0
            if premium < max_discount:
                continue  # 折价太夸张 = 数据异常（真实ETF折价极少超过5%）
            if premium < 0:  # 只留折价
                candidates.append((code, premium))

        target = min(candidates, key=lambda x: x[1]) if candidates else None
        target_code = target[0] if target else None

        # ---- 执行 1：卖出非目标持仓（停牌则跳过）----
        sell_codes = [c for c in holdings if c != target_code]
        for code in sell_codes:
            ps = px[code]
            if d not in ps.index:
                continue  # 停牌卖不掉，继续持有
            shares = holdings[code]
            fill = ps.at[d, "open"] * (1 - execution_delay) - slippage
            proceeds = shares * fill
            fee = commission(proceeds)
            cash += proceeds - fee
            trades.append((d, "卖出", code, shares, round(fill, 4)))
            del holdings[code]

        # ---- 执行 2：买入目标（不在持仓时，满仓买入）----
        if target_code and target_code not in holdings:
            ps = px[target_code]
            if d in ps.index:
                fill = ps.at[d, "open"] * (1 + execution_delay) + slippage
                # 按 100 份整数手买，买不起 100 份则跳过
                shares = int(cash / fill / 100) * 100
                if shares >= 100:
                    cost = shares * fill
                    fee = commission(cost)
                    if cost + fee <= cash + 1e-6:
                        cash -= cost + fee
                        holdings[target_code] = shares
                        trades.append((d, "买入", target_code, shares, round(fill, 4)))

        # ---- 估值：收盘价（停牌用最后可用收盘价）----
        total = cash
        for code, shares in holdings.items():
            ps = px[code]
            if d in ps.index:
                close_t = ps.at[d, "close"]
            else:
                close_t = ps["close"].loc[:d].iloc[-1]  # 最后可用价
            total += shares * close_t

        records.append({
            "date": d,
            "cash": cash,
            "pos_code": target_code if target_code in holdings else None,
            "shares": holdings.get(target_code, 0),
            "premium": target[1] * 100 if target else None,  # %
            "total": total,
        })

    nav_df = pd.DataFrame(records).set_index("date")

    # ---- 基准：沪深300 买入持有 ----
    bench = bench.set_index("date").sort_index()
    bench_close = bench["close"].reindex(nav_df.index).ffill()
    nav_df["bench"] = bench_close / bench_close.iloc[0] * params["capital"]
    nav_df["drawdown"] = nav_df["total"] / nav_df["total"].cummax() - 1.0
    return nav_df, trades


# ============================================================
# 3. 统计与报告
# ============================================================
def compute_stats(nav_df: pd.DataFrame, trades: list) -> dict:
    nav = nav_df["total"]
    days = (nav.index[-1] - nav.index[0]).days
    years = days / 365.25
    total_ret = nav.iloc[-1] / nav.iloc[0] - 1
    ann_ret = (1 + total_ret) ** (1 / years) - 1 if years > 0 and total_ret > -1 else float("nan")
    vol = nav.pct_change().std() * (252 ** 0.5)
    sharpe = (ann_ret - 0.02) / vol if vol > 0 else float("nan")
    max_dd = nav_df["drawdown"].min()
    calmar = ann_ret / abs(max_dd) if max_dd < 0 else float("nan")

    # 交易统计：按轮次（卖出一轮=平仓一轮）
    sells = [t for t in trades if t[1] == "卖出"]
    buys = [t for t in trades if t[1] == "买入"]
    win, loss = 0, 0
    hold_days = []
    for b, s in zip(buys, sells):  # 一一配对（策略最多1只持仓）
        if s[4] > b[4]:
            win += 1
        else:
            loss += 1
        hold_days.append((s[0] - b[0]).days)

    cash_days = int((nav_df["pos_code"].isna()).sum())
    return {
        "start": str(nav.index[0].date()),
        "end": str(nav.index[-1].date()),
        "years": round(years, 2),
        "total_return": total_ret,
        "annual_return": ann_ret,
        "max_drawdown": max_dd,
        "volatility": vol,
        "sharpe": sharpe,
        "calmar": calmar,
        "final_value": float(nav.iloc[-1]),
        "trades": len(trades),
        "buy_trades": len(buys),
        "sell_trades": len(sells),
        "win_rate": win / (win + loss) if (win + loss) else float("nan"),
        "avg_hold_days": sum(hold_days) / len(hold_days) if hold_days else 0.0,
        "cash_days": cash_days,
        "hold_days_ratio": 1 - cash_days / len(nav_df),
    }


def yearly_table(nav_df: pd.DataFrame) -> pd.DataFrame:
    nav = nav_df["total"]
    rows = []
    for year, sub in nav.groupby(nav.index.year):
        first, last = sub.iloc[0], sub.iloc[-1]
        rows.append({
            "年份": year,
            "收益": last / first - 1,
            "最大回撤": (sub / sub.cummax() - 1).min(),
        })
    return pd.DataFrame(rows).set_index("年份")


def plot(nav_df: pd.DataFrame, out: str = "discount_backtest.png") -> None:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print(f"\n未安装 matplotlib，跳过画图（可选: pip install matplotlib）")
        return

    # 中文字体（Windows 常见字体按优先级尝试）
    import matplotlib.font_manager as fm
    for name in ["Microsoft YaHei", "SimHei", "DengXian", "Noto Sans CJK SC"]:
        try:
            fm.findfont(name, fallback_to_default=False)
            matplotlib.rcParams["font.sans-serif"] = [name, "DejaVu Sans"]
            break
        except Exception:
            continue
    matplotlib.rcParams["axes.unicode_minus"] = False

    fig, axes = plt.subplots(2, 1, figsize=(12, 8), sharex=True,
                             gridspec_kw={"height_ratios": [3, 1]})
    ax1, ax2 = axes
    nav = nav_df["total"] / nav_df["total"].iloc[0]
    bench = nav_df["bench"] / nav_df["bench"].iloc[0]
    ax1.plot(nav_df.index, nav, label="折价率轮动", lw=1.5)
    ax1.plot(nav_df.index, bench, label="沪深300（买入持有）", lw=1.2, alpha=0.7)
    ax1.set_title("ETF 折价率轮动 · 回测净值（开盘价成交）")
    ax1.set_ylabel("净值（初始 = 1）")
    ax1.legend()
    ax1.grid(alpha=0.3)

    ax2.fill_between(nav_df.index, nav_df["drawdown"], 0, color="red", alpha=0.35)
    ax2.set_ylabel("回撤")
    ax2.grid(alpha=0.3)
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(out, dpi=130)
    print(f"净值曲线已保存: {out}")


def main() -> None:
    parser = argparse.ArgumentParser(description="ETF 折价率轮动策略 · 本地回测")
    parser.add_argument("--start", default="20190101", help="回测开始日期 YYYYMMDD")
    parser.add_argument("--end", default=None, help="回测结束日期 YYYYMMDD，默认今天")
    parser.add_argument("--capital", type=float, default=100000.0, help="初始资金")
    parser.add_argument("--max-etfs", type=int, default=None,
                        help="只测 N 只（优先取当前成交额已在策略区间的ETF），默认全部")
    parser.add_argument("--min-amount", type=float, default=5e6,
                        help="成交额下限（策略选股区间），默认500万")
    parser.add_argument("--max-amount", type=float, default=2e7,
                        help="成交额上限，默认2000万")
    parser.add_argument("--refresh", action="store_true", help="强制重新下载数据")
    parser.add_argument("--no-universe-cache", action="store_true", help="不用ETF快照缓存")
    parser.add_argument("--nav-mode", choices=["today", "prev"], default="prev",
                        help="净值口径: prev=前一日官方净值(默认,无未来函数,忠于聚宽原文逻辑); "
                             "today=当日净值(仅供研究: 折价率≈当日日内涨幅镜像,含未来函数,不可作为实盘预期)")
    parser.add_argument("--max-discount", type=float, default=10.0,
                        help="允许的最大折价率(%),超过视为数据异常,默认10")
    parser.add_argument("--slippage", type=float, default=0.1,
                        help="固定滑点(元/份),默认0.1分=0.001元; 迷你ETF真实滑点可能达0.5~2分")
    parser.add_argument("--execution-delay-bps", type=float, default=0.0,
                        help="9:25 选股、9:30 连续竞价下单的额外单边执行偏离（bps）；"
                             "日线回测无法取得真实9:30价格，建议做 10/30/50 敏感性测试")
    args = parser.parse_args()

    end = args.end or datetime.now().strftime("%Y%m%d")

    print("=" * 60)
    print(f"ETF 折价率轮动 · 本地回测  {datetime.now():%Y-%m-%d %H:%M}")
    print(f"区间: {args.start} ~ {end}   初始资金: {args.capital:,.0f}")
    print("=" * 60)

    # ---- 数据 ----
    print("\n[1/4] 构建 ETF 宇宙 ...")
    universe = build_universe(min_amount=args.min_amount, max_amount=args.max_amount,
                              max_etfs=args.max_etfs,
                              use_cache=not args.no_universe_cache)
    print(f"候选 ETF 共 {len(universe)} 只")

    print("\n[2/4] 下载日线行情 ...")
    price = load_price(universe["code"].tolist(), refresh=args.refresh)
    if not price:
        raise SystemExit("没有获取到任何日线数据")

    # 只给"历史上曾落入成交额区间"的 ETF 下载净值，省时间
    nav_codes = [c for c, df in price.items()
                 if ((df["amount"] >= args.min_amount) & (df["amount"] < args.max_amount)).any()]
    print(f"\n[3/4] 下载单位净值（{len(nav_codes)} 只曾落入成交额区间）...")
    nav = load_nav(nav_codes, refresh=args.refresh)

    print("\n[4/4] 加载基准（沪深300）...")
    bench = load_benchmark()

    # ---- 回测 ----
    params = {
        "start": args.start, "end": end,
        "capital": args.capital,
        "amount_min": args.min_amount, "amount_max": args.max_amount,
        "commission_rate": 0.00025, "min_commission": 5.0,
        "slippage": args.slippage / 100.0,
        "execution_delay_bps": args.execution_delay_bps,
        "nav_mode": args.nav_mode,
        "max_discount": -abs(args.max_discount) / 100.0,
    }
    print(f"\n开始回测（净值口径: {'前一日官方(无未来函数)' if args.nav_mode == 'prev' else '当日(IOPV近似,含未来函数)'}"
          f"，最大折价: {args.max_discount:.0f}%，滑点: {args.slippage:.2f}分/份，"
          f"9:30执行偏离: {args.execution_delay_bps:.0f}bps）...")
    nav_df, trades = backtest(price, nav, bench, params)

    stats = compute_stats(nav_df, trades)
    print("\n" + "=" * 60)
    print(f"回测区间: {stats['start']} ~ {stats['end']}  ({stats['years']} 年)")
    print("-" * 60)
    print(f"总收益        {stats['total_return']:>10.2%}")
    print(f"年化收益      {stats['annual_return']:>10.2%}")
    print(f"最大回撤      {stats['max_drawdown']:>10.2%}")
    print(f"年化波动      {stats['volatility']:>10.2%}")
    print(f"夏普(无风险2%) {stats['sharpe']:>10.2f}")
    print(f"卡玛比率      {stats['calmar']:>10.2f}")
    print(f"最终资产      {stats['final_value']:>10,.0f} 元")
    print("-" * 60)
    print(f"交易笔数      {stats['trades']}  （买{stats['buy_trades']} / 卖{stats['sell_trades']}）")
    print(f"胜率(按轮次)  {stats['win_rate']:>10.2%}")
    print(f"平均持有      {stats['avg_hold_days']:>8.1f} 天")
    print(f"持仓天数占比  {stats['hold_days_ratio']:>10.2%}  （空仓 {stats['cash_days']} 天）")

    print("\n分年表现：")
    yt = yearly_table(nav_df)
    for year, row in yt.iterrows():
        print(f"  {year}:  收益 {row['收益']:>8.2%}   最大回撤 {row['最大回撤']:>8.2%}")

    # 基准对照
    bench_ret = nav_df["bench"].iloc[-1] / nav_df["bench"].iloc[0] - 1
    print(f"\n同期沪深300买入持有: {bench_ret:.2%}")

    # ---- 保存 ----
    nav_df.to_csv("discount_backtest_nav.csv", encoding="utf-8-sig")
    with open("discount_backtest_report.json", "w", encoding="utf-8") as f:
        json.dump({k: (v if isinstance(v, (int, float, str)) or v is None else str(v))
                   for k, v in stats.items()},
                  f, ensure_ascii=False, indent=2)
    plot(nav_df)
    print("\n已保存: discount_backtest_nav.csv / discount_backtest_report.json")


if __name__ == "__main__":
    main()
