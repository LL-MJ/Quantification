# -*- coding: utf-8 -*-
"""ETF 动量轮动策略 — 配置文件

所有可调参数都集中在这里，改完保存即可生效，无需改动其他代码。
"""

# ==================== 数据 ====================
# 行情数据起始日期（YYYYMMDD），回测和首次拉取都从这里开始
START_DATE = "20190101"

# 行情数据缓存目录（下载一次后走本地缓存，避免反复请求接口）
DATA_DIR = "data"

# 行情数据源：
#   "auto"      东财优先，失败自动降级到新浪（推荐）
#   "eastmoney" 只用东方财富（fund_etf_hist_em）
#   "sina"      只用新浪财经（fund_etf_hist_sina）
# 说明：本机开了系统代理（如 Clash 的 127.0.0.1:7890）时，东财行情接口容易被代理
# 拦截而报 ProxyError；程序已自动绕过系统代理直连，若东财仍不通则改用新浪。
DATA_SOURCE = "auto"

# ==================== 策略 ====================
# 可选 ETF 池（前端策略编辑时的全部候选，按类别分组展示）
#   equity=股票  bond=债券  gold=黄金
AVAILABLE_ETFS = [
    # 宽基股票
    ("510300", "沪深300", "equity"),
    ("510500", "中证500", "equity"),
    ("512100", "中证1000", "equity"),
    ("159915", "创业板", "equity"),
    ("588000", "科创50", "equity"),
    ("510050", "上证50", "equity"),
    ("510880", "红利ETF", "equity"),
    # 跨境股票
    ("513100", "纳指ETF", "equity"),
    ("513500", "标普500", "equity"),
    ("159920", "恒生ETF", "equity"),
    # 行业股票
    ("512880", "证券ETF", "equity"),
    ("512480", "半导体ETF", "equity"),
    ("512010", "医药ETF", "equity"),
    ("512690", "酒ETF", "equity"),
    ("515790", "光伏ETF", "equity"),
    # 债券（防守资产）
    ("511010", "国债ETF", "bond"),
    ("511260", "十年国债", "bond"),
    ("511880", "银华日利", "bond"),
    # 商品（防守/另类资产）
    ("518880", "黄金ETF", "gold"),
]

# 默认选中的 ETF 池（首次打开前端时的默认勾选）
# 动量轮动的关键：池子里要同时有"进攻"和"防守"资产，
# 行情差的时候资金才会自动躲进债券/黄金，而不是硬扛亏损。
ETF_POOL = [
    ("510300", "沪深300", "equity"),
    ("510500", "中证500", "equity"),
    ("159915", "创业板", "equity"),
    ("510880", "红利ETF", "equity"),
    ("513100", "纳指ETF", "equity"),
    ("518880", "黄金ETF", "gold"),
    ("511010", "国债ETF", "bond"),
]

# 动量窗口：用过去多少个交易日的收益率作为动量（20 ≈ 一个月）
MOMENTUM_WINDOW = 20

# 持有动量最强的前几只（建议 1~2 只，集中度越高波动越大）
HOLD_TOP_N = 2

# 动量下限：动量低于该值的标的不会入选。
# 0 = 只有"最近在上涨"的才持有；行情普跌时自动空仓/持有防守资产。
MIN_MOMENTUM = 0.0

# 调仓间隔（交易日），20 ≈ 每月调仓一次
REBALANCE_EVERY = 20

# ==================== 资金与费用 ====================
# 初始资金（元），回测用
INITIAL_CAPITAL = 100000

# 佣金费率（双边收取），万5
COMMISSION_RATE = 0.0005
# 单笔最低佣金（元）
MIN_COMMISSION = 5.0
# 滑点（按成交金额比例，双边）
SLIPPAGE_RATE = 0.0005

# 基准 ETF 代码（回测中与"买入持有"对比）
BENCHMARK_CODE = "510300"

# ==================== 通知（可选） ====================
# 二选一或都配。不配置则建议只打印在控制台。
#
# Server酱（推送到微信）：https://sct.ftqq.com 用 GitHub 登录后获取 SendKey
SERVERCHAN_KEY = ""

# 企业微信机器人：在群里添加机器人，复制 Webhook 地址填到这里
WECHAT_WEBHOOK = ""

# ==================== 持仓记录 ====================
# 记录当前持仓与上次调仓日期的文件（程序自动维护）
POSITION_FILE = "positions.json"

# ==================== 本地数据库 ====================
# 回测结果 / 历史订单 / 当前持仓 存储文件（前端仪表盘读取）
DB_FILE = "quant.db"


def default_params() -> dict:
    """返回默认策略参数（前端策略编辑面板的初始值）。

    前端每次回测都会传入一套完整参数，这里作为"重置为默认"的基准。
    """
    return {
        "etf_pool": [list(x) for x in ETF_POOL],   # [[代码,名称,类别], ...]
        "momentum_window": MOMENTUM_WINDOW,
        "hold_top_n": HOLD_TOP_N,
        "min_momentum": MIN_MOMENTUM,
        "rebalance_every": REBALANCE_EVERY,
        "initial_capital": INITIAL_CAPITAL,
        "commission_rate": COMMISSION_RATE,
        "min_commission": MIN_COMMISSION,
        "slippage_rate": SLIPPAGE_RATE,
        "benchmark_code": BENCHMARK_CODE,
    }
