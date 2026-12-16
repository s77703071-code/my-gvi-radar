"""Shared navigation catalog for the existing analysis modules."""

from types import MappingProxyType


# Keep the route identifier compatible with stored in-session selections.
RADAR = "🚀 華爾街機構級三核心策略雷達"
RADAR_DISPLAY_NAME = "選股雷達"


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
    RADAR: "🏦 選股與市場掃描",
    "🏦 台股三大法人獨立選股策略": "🏦 選股與市場掃描",
    "📊 當日全市場三大法人佔股本比 Top 10": "🏦 選股與市場掃描",
    "🧭 投資組合理財": "🧭 投資組合",
})

DUAL_GRID_MODULE = "🧠 智慧型雙策略網格系統"
GRID_WORKSPACE = "🧰 智慧網格交易"
GRID_GENERATOR = "🤖 網格自動生成器"
GRID_COMPARE = "⚖️ 網格／持有／定期定額比較"
PORTFOLIO = "🧭 投資組合理財"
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


# Presentation only: the original keys remain in session state, role checks,
# navigation callbacks, feature flags and the audit trail.
MODULE_LABELS = MappingProxyType({
    "📊 彩色 K 線圖與成交量": "K線圖",
    "📦 籌碼流向參考": "籌碼",
    GRID_WORKSPACE: "網格",
    GRID_GENERATOR: "網格",
    GRID_COMPARE: "網格比較",
    DUAL_GRID_MODULE: "雙策略",
    BACKTEST: "回測",
    "💸 配息複利策略": "配息",
    RADAR: RADAR_DISPLAY_NAME,
    "🏦 台股三大法人獨立選股策略": "法人選股",
    "📊 當日全市場三大法人佔股本比 Top 10": "法人排行",
    PORTFOLIO: "投資組合",
})
GROUP_LABELS = MappingProxyType({
    "📈 圖表與籌碼": "看盤",
    "⚖️ 策略與回測": "策略",
    "🏦 選股與市場掃描": "選股",
    "🧭 投資組合": "資產",
})
RESEARCH_NOTES_LABEL = "研究筆記"
STOCK_DIAGNOSIS_LABEL = "個股診斷"


def _plain_label(label):
    if not isinstance(label, str):
        return label
    prefix, separator, rest = label.partition(" ")
    return rest if separator and prefix and not any(char.isalnum() for char in prefix) else label


def module_display_name(module):
    return _plain_label(MODULE_LABELS.get(module, module))


def group_display_name(group):
    return _plain_label(GROUP_LABELS.get(group, group))




def analysis_feature_statuses(factor_study_enabled):
    """Map user-visible research capabilities to real runs, not new routes."""
    return (
        (
            "GVI 因子驗證",
            "可使用" if factor_study_enabled else "此環境未開放",
            "選股雷達 → 因子驗證 → 驗證 GVI 與 QARP（需歷史公告財務 CSV）。"
            if factor_study_enabled else
            "歷史驗證入口尚未啟用；選股雷達原有 GVI 篩選不受影響。",
        ),
        (
            "熱力圖",
            "回測內提供，非獨立模組",
            "「回測」完成且有期間報酬後，查看「每期報酬顏色表」；不是全市場熱力圖。",
        ),
        (
            "進出場時機",
            "未開放獨立模組",
            "可在「回測」檢查策略進出條件；不提供即時買賣指令。",
        ),
    )
