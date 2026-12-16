"""Traditional Chinese display names only; indicator ids stay stable."""
from math import isfinite
import re

INDICATOR_LABELS = {
    "KD": "隨機指標",
    "MACD": "指數平滑異同平均線",
    "RSI": "相對強弱指標",
    "BIAS（乖離率）": "均線乖離率",
    "ATR（波動幅度）": "平均真實波幅",
    "OBV（能量潮）": "能量潮",
    "CCI（順勢指標）": "順勢指標",
    "ADX（趨勢強度）": "趨勢強度",
    "EMA 12": "12 期指數移動平均線",
    "EMA 26": "26 期指數移動平均線",
}


def chart_label(label):
    return INDICATOR_LABELS.get(label, label)


def _display_date(value, *, intraday):
    raw = str(value)
    date = re.match(r"(?:(\d{4})-)?(\d{2})-(\d{2})(?:[ T](\d{2}:\d{2}))?", raw)
    if not date:
        return "日期未提供"
    year, month, day, time = date.groups()
    full = f"{year}年" if year else ""
    return full + f"{month}月{day}日" + (f" {time}" if intraday and time else "")


def _number(value, digits=2):
    try:
        numeric = float(value)
        return f"{numeric:,.{digits}f}" if isfinite(numeric) else "無資料"
    except (TypeError, ValueError):
        return "無資料"


def candlestick_hover(prices, labels, *, intraday=False):
    """Explicit text disables renderer-generated English OHLC labels."""
    result = []
    fields = ["Open", "High", "Low", "Close"]
    if "Volume" in prices:
        fields.append("Volume")
    for stamp, values in zip(labels, prices[fields].itertuples(index=False, name=None), strict=True):
        details = [f"日期：{_display_date(stamp, intraday=intraday)}"]
        for pos, (label, value) in enumerate(zip(("開盤價", "最高價", "最低價", "收盤價", "成交量"), values)):
            details.append(f"{label}：{_number(value, 0 if pos == 4 else 2)}")
        result.append("<br>".join(details))
    return result


def trace_hover(labels, series_name, *, intraday=False, whole_numbers=False):
    digits = 0 if whole_numbers else 2
    return [
        f"日期：{_display_date(label, intraday=intraday)}<br>{series_name}：%{{y:,.{digits}f}}<extra></extra>"
        for label in labels
    ]


LEGACY_TOOLS_ZH = {
    "Download plot as a png": "下載圖表",
    "Download plot": "下載圖表",
    "Zoom": "框選縮放",
    "Pan": "平移",
    "Box Select": "框選資料",
    "Lasso Select": "套索選取",
    "Zoom in": "放大",
    "Zoom out": "縮小",
    "Autoscale": "自動調整比例",
    "Reset axes": "還原圖表視野",
    "Toggle Spike Lines": "切換十字輔助線",
    "Show closest data on hover": "顯示最近資料",
    "Compare data on hover": "比較同日資料",
    "Draw line": "畫直線",
    "Draw open path": "畫筆",
    "Draw closed path": "畫封閉圖形",
    "Draw circle": "畫橢圓",
    "Draw rectangle": "畫矩形",
    "Draw text": "新增文字",
    "Erase active shape": "擦除標記",
    "Turntable rotation": "旋轉圖表",
}
