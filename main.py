# -*- coding: utf-8 -*-
"""ETF 动量轮动 · 每日扫描主程序（半自动：机器给建议，人确认执行）

用法:
    python main.py                # 每日运行：显示动量排名，到调仓日时给出买卖建议
    python main.py --confirm      # 手动完成交易后执行：把目标持仓记为当前持仓
    python main.py --force        # 忽略调仓间隔，立即给出建议（首次运行推荐）
    python main.py --refresh      # 强制重新下载全部行情数据
"""
import argparse
import json
import os
from datetime import datetime

import pandas as pd

from config import POSITION_FILE, REBALANCE_EVERY
import db
from data import load_all
from notify import send_message
from strategy import select_targets


def load_positions() -> dict:
    """读取本地持仓记录，文件不存在时返回空持仓。"""
    if not os.path.exists(POSITION_FILE):
        return {"last_rebalance": None, "holdings": []}
    with open(POSITION_FILE, encoding="utf-8") as f:
        return json.load(f)


def save_positions(last_rebalance: str, holdings: list) -> None:
    """把持仓记录写回文件。"""
    with open(POSITION_FILE, "w", encoding="utf-8") as f:
        json.dump(
            {"last_rebalance": last_rebalance, "holdings": holdings},
            f, ensure_ascii=False, indent=2,
        )


def trading_calendar(data: dict) -> list:
    """所有 ETF 交易日期的并集（排序后），用于计算调仓间隔。"""
    return sorted({d for df in data.values() for d in df["date"]})


def main() -> None:
    parser = argparse.ArgumentParser(description="ETF 动量轮动 · 每日扫描")
    parser.add_argument("--confirm", action="store_true",
                        help="手动交易完成后，记录目标持仓为当前持仓")
    parser.add_argument("--force", action="store_true",
                        help="忽略调仓间隔，立即给出建议")
    parser.add_argument("--refresh", action="store_true",
                        help="强制重新下载行情数据")
    args = parser.parse_args()

    print("=" * 56)
    print(f"ETF 动量轮动 · 每日扫描  {datetime.now():%Y-%m-%d %H:%M}")
    print("=" * 56)

    # ---- 1. 加载数据 ----
    print("\n[1/3] 加载行情数据 ...")
    data = load_all(force=args.refresh)
    if not data:
        print("数据加载失败，退出。")
        return

    # ---- 2. 计算动量排名与目标持仓 ----
    print("\n[2/3] 计算动量排名 ...")
    ranked, targets = select_targets(data)

    print(f"\n{'排名':<4}{'代码':<8}{'名称':<10}{'动量':>12}")
    print("-" * 42)
    target_codes = {t["code"] for t in targets}
    for i, r in enumerate(ranked, 1):
        star = " ★" if r["code"] in target_codes else ""
        print(f"{i:<4}{r['code']:<8}{r['name']:<10}{r['momentum'] * 100:>10.2f}%{star}")
    if not targets:
        print("（所有标的动量均不达标，建议空仓观望）")

    # ---- 3. 生成或确认调仓建议 ----
    positions = load_positions()
    holdings = positions.get("holdings", [])
    last_rebalance = positions.get("last_rebalance")

    if args.confirm:
        # 人已经手动执行完交易：先记录买卖订单，再把目标持仓记为当前持仓
        current_codes = {h["code"] for h in holdings}
        target_codes = {t["code"] for t in targets}
        now = datetime.now().strftime("%Y-%m-%d")
        live_trades = []
        for t in targets:
            if t["code"] not in current_codes:
                live_trades.append((now, "买入", t["code"]))
        for h in holdings:
            if h["code"] not in target_codes:
                live_trades.append((now, "卖出", h["code"]))
        if live_trades:
            db.record_live_trades(live_trades)
            print(f"\n[3/3] 已记录实盘订单 {len(live_trades)} 笔（写入数据库）")

        new_holdings = [{"code": t["code"], "name": t["name"]} for t in targets]
        save_positions(now, new_holdings)
        db.sync_positions(new_holdings)
        print(f"      持仓 {[h['code'] for h in holdings]} → {[h['code'] for h in new_holdings]}")
        print(f"      下次调仓在 {REBALANCE_EVERY} 个交易日后。")
        return

    # 判断是否到调仓日（首次运行或 --force 直接进入调仓）
    if args.force or not last_rebalance:
        due = True
    else:
        since = sum(1 for d in trading_calendar(data) if d > pd.Timestamp(last_rebalance))
        due = since >= REBALANCE_EVERY

    if not due:
        print(f"\n[3/3] 未到调仓日（距上次调仓 {since} / {REBALANCE_EVERY} 个交易日），仅观察，无需操作。")
        return

    # 到调仓日：对比当前持仓与目标持仓，生成买卖建议
    current_codes = {h["code"] for h in holdings}
    to_buy = [t for t in targets if t["code"] not in current_codes]
    to_sell = [h for h in holdings if h["code"] not in target_codes]

    lines = []
    if to_buy:
        lines.append("【买入】")
        lines += [f"  {t['code']} {t['name']}  (动量 {t['momentum'] * 100:.2f}%)"
                  for t in to_buy]
    if to_sell:
        lines.append("【卖出】")
        lines += [f"  {h['code']} {h['name']}" for h in to_sell]
    if not lines:
        lines.append("持仓不变，无需操作")

    print("\n[3/3] 调仓建议：")
    for line in lines:
        print(" ", line)

    if to_buy or to_sell:
        lines.append("\n（请手动执行交易，完成后运行: python main.py --confirm）")
        send_message("ETF动量轮动 · 调仓建议", "\n".join(lines))
    else:
        send_message("ETF动量轮动 · 今日无操作", "\n".join(lines))


if __name__ == "__main__":
    main()
