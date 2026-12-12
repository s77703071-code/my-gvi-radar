"""Shared navigation catalog for the existing analysis modules."""

from types import MappingProxyType


# Entries with the same category stay together while preserving the
# module names used by session state and page dispatch.
MODULE_GROUPS = MappingProxyType({
    "📊 彩色 K 線圖與成交量": "📈 圖表與籌碼",
    "📦 籌碼流向參考": "📈 圖表與籌碼",
    "🤖 網格自動生成器": "⚖️ 策略與回測",
    "⚖️ 網格／持有／定期定額比較": "⚖️ 策略與回測",
    "🧪 技術指標自訂策略回測": "⚖️ 策略與回測",
    "💸 配息複利策略": "⚖️ 策略與回測",
    "🧠 智慧型雙策略網格系統": "⚖️ 策略與回測",
    "🚀 華爾街機構級三核心策略雷達": "🏦 選股與市場掃描",
    "🏦 台股三大法人獨立選股策略": "🏦 選股與市場掃描",
    "📊 當日全市場三大法人佔股本比 Top 10": "🏦 選股與市場掃描",
    "🧭 投資組合理財": "🧭 投資組合",
})

DUAL_GRID_MODULE = "🧠 智慧型雙策略網格系統"
GRID_WORKSPACE = "🧰 智慧網格交易"
GRID_GENERATOR = "🤖 網格自動生成器"
GRID_COMPARE = "⚖️ 網格／持有／定期定額比較"
PORTFOLIO = "🧭 投資組合理財"
RADAR = "🚀 華爾街機構級三核心策略雷達"
BACKTEST = "🧪 技術指標自訂策略回測"
GRID_PAGES = (GRID_GENERATOR, GRID_COMPARE, DUAL_GRID_MODULE)
GRID_PAGE_KEY = "workbench_grid_page"
FIXED_GRID_PAGE = "固定價位回測"
FIXED_GRID_PLAN_KEY = "workbench_fixed_grid_plan"
HISTORICAL_REPLAY = "⏮️ 歷史重播訓練"
PAPER_TRADING = "🧪 常駐模擬交易"
COMPETITION = "🏆 模擬競賽"
MEMBER_BENEFITS = "🎟️ 會員權益"
MEMBER_STORE = "🎁 會員商城"
EDUCATION = "📘 投資教育"
COMMUNITY = "💬 公告與討論"
BACKGROUND = "🛠️ 背景工作"
HEDGE = "🛡️ 智慧避險"
TRADE_JOURNAL = "📓 交易與研究日誌"
