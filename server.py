# -*- coding: utf-8 -*-
"""本地 Web 服务：在浏览器里查看回测结果、编辑策略、触发回测。

用法:
    python server.py
然后浏览器打开 http://127.0.0.1:8000

说明: 只监听本机地址，仅自己电脑能访问，不会暴露到外网。
"""
import threading
import uuid

from flask import Flask, jsonify, request, send_from_directory

import db
from config import AVAILABLE_ETFS, default_params

app = Flask(__name__, static_folder="static")

# 后台回测任务状态: task_id -> {"status": "running"|"done"|"error", "message", "backtest_id"}
_TASKS = {}
_TASKS_LOCK = threading.Lock()


@app.route("/")
def index():
    """前端页面。"""
    return send_from_directory("static", "index.html")


# ==================== 元信息 ====================

@app.route("/api/meta")
def api_meta():
    """候选 ETF 池 + 默认策略参数（前端初始化用）。"""
    return jsonify({
        "available_etfs": [{"code": c, "name": n, "kind": k} for c, n, k in AVAILABLE_ETFS],
        "default_params": default_params(),
    })


@app.route("/api/rank")
def api_rank():
    """当前动量排名（按最近一个交易日）。"""
    params = default_params()
    try:
        from data import load_all
        from strategy import select_targets
        data = load_all(etf_pool=params["etf_pool"])
        ranked, targets = select_targets(data, params)
        return jsonify({
            "ranked": ranked,
            "targets": [t["code"] for t in targets],
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ==================== 回测 ====================

@app.route("/api/backtests")
def api_backtests():
    """回测列表。"""
    return jsonify(db.list_backtests())


@app.route("/api/backtests/<int:bid>")
def api_backtest(bid):
    """单个回测的完整数据（净值 + 交易）。"""
    data = db.get_backtest(bid)
    if data is None:
        return jsonify({"error": "not found"}), 404
    return jsonify(data)


@app.route("/api/backtests/<int:bid>", methods=["DELETE"])
def api_delete_backtest(bid):
    """删除一个回测。"""
    ok = db.delete_backtest(bid)
    if not ok:
        return jsonify({"error": "not found"}), 404
    return jsonify({"ok": True})


@app.route("/api/backtest", methods=["POST"])
def api_run_backtest():
    """异步执行回测，返回 task_id，前端轮询 /api/task/<task_id> 查询进度。"""
    params = request.get_json(force=True)
    if not params or "etf_pool" not in params:
        return jsonify({"error": "参数不完整"}), 400

    task_id = uuid.uuid4().hex
    with _TASKS_LOCK:
        _TASKS[task_id] = {"status": "running", "message": "回测进行中…", "backtest_id": None}

    def _worker():
        try:
            from backtest import run_backtest
            bid = run_backtest(params)
            with _TASKS_LOCK:
                _TASKS[task_id] = {"status": "done", "message": "完成", "backtest_id": bid}
        except Exception as e:  # noqa: BLE001
            with _TASKS_LOCK:
                _TASKS[task_id] = {"status": "error", "message": str(e), "backtest_id": None}

    threading.Thread(target=_worker, daemon=True).start()
    return jsonify({"task_id": task_id})


@app.route("/api/task/<task_id>")
def api_task(task_id):
    """查询回测任务进度。"""
    with _TASKS_LOCK:
        t = _TASKS.get(task_id)
    if t is None:
        return jsonify({"error": "task not found"}), 404
    return jsonify(t)


# ==================== 订单与持仓 ====================

@app.route("/api/trades")
def api_trades():
    """订单记录，?source=all|live|backtest"""
    source = request.args.get("source", "all")
    limit = int(request.args.get("limit", 500))
    return jsonify(db.list_trades(source=source, limit=limit))


@app.route("/api/positions")
def api_positions():
    """当前持仓。"""
    return jsonify(db.get_positions())


# ==================== 策略预设 ====================

@app.route("/api/strategies", methods=["GET"])
def api_list_strategies():
    return jsonify(db.list_strategies())


@app.route("/api/strategies", methods=["POST"])
def api_save_strategy():
    body = request.get_json(force=True)
    name = (body.get("name") or "").strip()
    params = body.get("params")
    if not name or not params:
        return jsonify({"error": "名称和参数不能为空"}), 400
    sid = db.save_strategy(name, params)
    return jsonify({"id": sid})


@app.route("/api/strategies/<int:sid>", methods=["DELETE"])
def api_delete_strategy(sid):
    ok = db.delete_strategy(sid)
    if not ok:
        return jsonify({"error": "not found"}), 404
    return jsonify({"ok": True})


if __name__ == "__main__":
    db.init_db()
    print("=" * 50)
    print("  ETF 动量轮动 · 本地仪表盘")
    print("  请在浏览器打开: http://127.0.0.1:8000")
    print("  (按 Ctrl+C 停止)")
    print("=" * 50)
    app.run(host="127.0.0.1", port=8000, debug=False)
