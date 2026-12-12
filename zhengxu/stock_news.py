"""Capture ticker news metadata independently of any model output."""

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from hashlib import sha256
import re
from urllib.parse import quote, urlsplit

from .research_strategy_evidence import json_bytes


WRITTEN_LINK = re.compile(r"(?i)(?:[a-z][a-z0-9+.-]*://|www\.)[^\s<>)\]。，、；！？（）]+")
NEWS_REFERENCE = re.compile(r"(?<![A-Za-z0-9])N[0-9]{1,6}(?![A-Za-z0-9])",re.IGNORECASE)


@dataclass(frozen=True)
class NewsSource:
    reference: str
    title: str
    publisher: str | None
    published_at: str | None
    url: str | None
    link_kind: str | None


@dataclass(frozen=True)
class NewsEvidence:
    retrieved_at: datetime
    sources: tuple[NewsSource, ...]
    available: bool


def _text(value, limit):
    if not isinstance(value, str):
        return ""
    return " ".join(WRITTEN_LINK.sub("", value).split())[:limit]


def _published(value, observed):
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            stamp = datetime.fromtimestamp(value, timezone.utc)
        elif isinstance(value, str):
            stamp = datetime.fromisoformat(value)
            if stamp.tzinfo is None:
                return None
        else:
            return None
    except (ValueError, TypeError, OverflowError, OSError):
        return None
    if stamp > observed:
        return None
    return stamp.astimezone(timezone.utc).isoformat(timespec="seconds")


def _article_link(value):
    value = value.get("url") if isinstance(value, dict) else value
    if not isinstance(value, str) or len(value) > 1500 or any(ch.isspace() or ch in '\\<>"\x00' for ch in value):
        return None
    try:
        link = urlsplit(value)
        host = link.hostname or ""
        if (link.scheme != "https" or link.username or link.password or link.port not in (None, 443)
                or not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,63}", host)
                or host.endswith((".localhost", ".local", ".internal", ".test"))
                or not link.path.strip("/")):
            return None
    except ValueError:
        return None
    return value


def _source_link(content, item):
    options = (
        (_article_link(content.get("canonicalUrl")), "來源標示的文章連結"),
        (_article_link(content.get("clickThroughUrl")), "來源提供的閱讀連結"),
        (_article_link(item.get("link")), "來源提供的閱讀連結"),
    )
    yahoo_url = None
    for url, kind in options:
        if not url:
            continue
        host = urlsplit(url).hostname
        if host == "yahoo.com" or host.endswith(".yahoo.com"):
            yahoo_url = yahoo_url or url
        else:
            return url, kind
    return (yahoo_url, "Yahoo Finance 頁面") if yahoo_url else (None, None)


def capture_stock_news(stock, *, now=None):
    observed = now or datetime.now(timezone.utc)
    try:
        items = stock.news
    except Exception:
        return NewsEvidence(observed, (), False)
    if not isinstance(items, (list, tuple)):
        return NewsEvidence(observed, (), False)
    sources, seen = [], set()
    for item in items[:20]:
        if not isinstance(item, dict):
            continue
        nested = item.get("content")
        content = nested if isinstance(nested, dict) else item
        title = _text(content.get("title") or item.get("title"), 250)
        if not title:
            continue
        publisher = content.get("provider") or item.get("publisher")
        if isinstance(publisher, dict):
            publisher = publisher.get("displayName")
        publisher = _text(publisher, 100) or None
        url, kind = _source_link(content, item)
        published = _published(content.get("pubDate") or item.get("providerPublishTime"), observed)
        identity = url or (title, publisher)
        if identity in seen:
            continue
        seen.add(identity)
        sources.append(NewsSource(f"N{len(sources)+1:02}", title, publisher, published, url, kind))
        if len(sources) == 8:
            break
    return NewsEvidence(observed, tuple(sources), True)


def _metadata(source):
    publisher = source.publisher or "媒體未提供"
    date = source.published_at or "發布時間未能核對"
    return f"{source.reference}｜{source.title}（{publisher}，{date}）"


def news_prompt(evidence):
    if not evidence.sources:
        return "Yahoo Finance 未提供可用的新聞線索。"
    return "\n".join((
        "以下為 Yahoo Finance 回傳的標題與出版資訊，文章內容尚未核對。僅可列為待查線索。",
        *(_metadata(source) for source in evidence.sources),
    ))


def news_report(evidence):
    if not evidence.sources:
        reason = "本次未取得 Yahoo Finance 新聞資料。" if not evidence.available else "本次沒有可列出的新聞線索。"
        return f"#### 本次新聞來源\n{reason}"
    lines = ["#### 本次新聞來源", f"Yahoo Finance 擷取於 {evidence.retrieved_at.isoformat(timespec='seconds')}。"
             "標題、媒體及發布時間來自供應者，原文與事件仍待查證。"]
    for source in evidence.sources:
        label = re.sub(r"([\\`*_{}\[\]<>#!|])", r"\\\1", _metadata(source))
        if source.url:
            target = quote(source.url, safe=":/?&=#%+@,;~!$'*.-_")
            link = f"[{source.link_kind}]({target})"
        else:
            link = "來源未提供可用連結"
        lines.append(f"- {label}｜{link}")
    return "\n".join(lines)


def remove_model_links(analysis):
    """Keep model text separate from links captured independently by the app."""
    analysis = WRITTEN_LINK.sub("（參見程式來源）", analysis)
    return analysis.replace("[", r"\[").replace("]", r"\]")


def audit_stock_news(analysis, evidence, *, symbol=None):
    """Bind Gemini's source labels to the metadata captured before generating the report."""
    available = {source.reference for source in evidence.sources}
    used, unknown = {}, {}

    def resolve(match):
        reference = match.group().upper()
        if reference in available:
            used[reference] = None
            return reference
        unknown[reference] = None
        return f"（未核對的新聞編號 {reference}）"

    checked = NEWS_REFERENCE.sub(resolve,remove_model_links(analysis))
    captured = {
        "schema":1,"symbol":symbol,"provider":"Yahoo Finance","retrieved_at":evidence.retrieved_at.isoformat(),
        "available":evidence.available,"sources":[asdict(source) for source in evidence.sources],
    }
    audit = {**captured,"source_sha256":sha256(json_bytes(captured)).hexdigest(),
             "referenced_ids":list(used),"unrecognized_ids":list(unknown)}
    lines = ["#### 新聞引用查核"]
    if used:
        lines.append("報告提到的已列來源 " + "、".join(used) + "。")
    else:
        lines.append("本次解讀沒有引用可對回的新聞編號。")
    if unknown:
        lines.append("未取得相符來源 " + "、".join(unknown) + "。相關敘述仍待查證。")
    undated = [source.reference for source in evidence.sources if source.reference in used and not source.published_at]
    unlinked = [source.reference for source in evidence.sources if source.reference in used and not source.url]
    if undated:
        lines.append("發布時間待核對 " + "、".join(undated) + "。")
    if unlinked:
        lines.append("連結未提供 " + "、".join(unlinked) + "。")
    lines.append("核對範圍為來源編號、標題與供應商資訊。原文及事件須另行查證。")
    return checked, "\n".join(lines), audit
