"""Free, timestamped news for event markets: Google News RSS (searchable), Cointelegraph RSS (filtered locally), GDELT DOC API.

Only HEADLINES + publication time + source are used (never article text). Every item carries a UTC timestamp so that any
analysis can be reproduced "as of" a moment: items published after `as_of` are dropped.
Verified live from the build sandbox: Google News RSS and Cointelegraph RSS. GDELT is implemented from its public API docs but was
unreachable from the sandbox (connection reset by the egress proxy), so it is UNVERIFIED here.
"""
import asyncio
import json
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus

from ..polymarket.http import ApiClient

CRYPTO_WORDS = re.compile(r"\b(crypto|bitcoin|btc|ethereum|eth|solana|xrp|token|blockchain|stablecoin|defi|coin)\b", re.I)
_STOP = {"will", "the", "a", "an", "of", "in", "on", "by", "at", "to", "be", "is", "are", "does", "do", "any", "before", "after", "than", "or", "and", "for",
         "this", "that", "with", "from", "have", "has", "reach", "above", "below", "between", "price", "yes", "no", "more", "less", "over", "under", "its", "it"}
_DATE = re.compile(r"\b(by|before|in|on|until|during|after)\s+((jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s*\d{0,2}(,?\s*\d{4})?|\d{4}|q[1-4]|end of [a-z]+)\b.*$", re.I)
# Headlines about betting odds / prediction markets would leak the market's OWN price into the AI's input, so they are never used.
_LEAK = re.compile(r"\b(odds|prediction markets?|polymarket|kalshi|betting|sportsbook|implied probability)\b", re.I)
_LEAD = re.compile(r"^(will|is|are|does|do|did|can|has|have)\s+", re.I)


@dataclass
class NewsItem:
    title: str
    url: str
    source: str
    published_at: datetime  # UTC
    provider: str

    def to_json(self) -> dict:
        d = asdict(self)
        d["published_at"] = self.published_at.isoformat()
        return d


def _utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def clean_title(t: str, source: str = "") -> str:
    t = re.sub(r"\s+", " ", t or "").strip()
    return t[: -len(source) - 3].strip() if source and t.endswith(f" - {source}") else t  # Google appends " - Publisher"


# ------------------------------------------------------------------ query building
_CAP = re.compile(r"(?:[A-Z][A-Za-z0-9\.\-']*|[A-Za-z]*[0-9][A-Za-z0-9\.\-]*)")  # capitalised words, acronyms, anything with a digit
_MONTHS = {"january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december",
           "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"}
_NUMERIC = re.compile(r"^\d+([\-\u2013]\d+)?(st|nd|rd|th)?$")  # 2026, 1-7, 31st: dates, not topics
_CORE_SKIP = _MONTHS | _STOP | {"what", "was", "found", "how", "when", "who", "which", "new", "any", "top", "per", "next", "first", "last", "year", "month", "week", "day"}


def _clean(market: dict) -> str:
    text = market.get("question") or market.get("event_title") or ""
    text = _DATE.sub("", _LEAD.sub("", text.strip().rstrip("?").strip()))
    return re.sub(r"\.\.\.|\u2026", " ", text)


def key_phrases(market: dict) -> list[str]:
    """Sequences of distinctive words, in order: 'Clarity Act', 'H.R.3633', 'Satoshi', 'Bitcoin'. Sentence-initial filler is already stripped."""
    words, phrases, cur = re.findall(r"[A-Za-z0-9][A-Za-z0-9\.\-']*", _clean(market)), [], []
    for w in words:
        if _CAP.fullmatch(w) and w.lower() not in _CORE_SKIP and not _NUMERIC.match(w):
            if any(ch.isdigit() for ch in w):  # 'H.R.3633', 'RSA-2048', '1B': identifiers stand alone, never glued into a quoted phrase
                if cur:
                    phrases.append(" ".join(cur)); cur = []
                phrases.append(w)
            else:
                cur.append(w)
        else:
            if cur:
                phrases.append(" ".join(cur)); cur = []
    if cur:
        phrases.append(" ".join(cur))
    seen, out = set(), []
    for p in phrases:
        if p.lower() not in seen:
            seen.add(p.lower()); out.append(p)
    return out


_GENERIC = {"bitcoin", "btc", "ethereum", "eth", "solana", "sol", "xrp", "crypto", "cryptocurrency", "ripple", "dogecoin", "doge", "token"}


def boosters(market: dict) -> list[str]:
    """Content words (e.g. 'quantum-resistant', 'upgrade') that make a search specific when the only capitalised term is a generic asset name."""
    words = re.findall(r"[A-Za-z][A-Za-z\-']{5,}", _clean(market))
    return list(dict.fromkeys(w for w in words if w.lower() not in _CORE_SKIP and w.lower() not in _GENERIC))[:3]


def key_terms(market: dict) -> list[str]:
    """Distinctive single words (core terms) used to judge relevance. Falls back to all content words when nothing is capitalised."""
    core = [w for p in key_phrases(market) for w in p.split()]
    if core and all(w.lower() in _GENERIC for w in core) and boosters(market):
        # 'Bitcoin quantum-resistant upgrade': 'Bitcoin' alone matches every price headline, so relevance is judged on the specific words
        return [part for b in boosters(market) for part in re.split(r"[-']", b) if len(part) >= 5][:6]
    if core:
        return list(dict.fromkeys(core))[:8]
    return [w for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9\.\-']*", _clean(market)) if w.lower() not in _CORE_SKIP and len(w) > 2][:6]


def build_query(market: dict) -> str:
    """e.g. 'Clarity Act (H.R.3633) signed into law in 2026?' -> '"Clarity Act" H.R.3633 crypto'. Multi-word proper nouns are quoted, the rest is free text."""
    phrases = key_phrases(market)
    words_only = [p for p in phrases if not any(ch.isdigit() for ch in p)]
    phrases = (words_only or phrases)[:4]  # identifiers with digits are optional: they must not make the search too narrow
    if not phrases:
        phrases = key_terms(market)[:4]
    if not phrases:
        return ""
    if all(p.lower() in _GENERIC for p in phrases) and boosters(market):
        phrases = phrases + boosters(market)
    q = " ".join(f'"{p}"' if " " in p else p for p in phrases)
    return q if CRYPTO_WORDS.search(q) else f"{q} crypto"


def relevant(item: NewsItem, terms: list[str]) -> bool:
    """The headline must contain enough of the distinctive terms: 1 of 1-2, otherwise 2 (so 'Clarity Act' is not matched by 'Social Security')."""
    if not terms:
        return True
    t = item.title.lower()
    hits = sum(1 for w in terms if w.lower() in t)
    return hits >= (1 if len(terms) <= 2 else 2)


# ------------------------------------------------------------------ parsers (pure)
def parse_rss(xml_text: str, provider: str) -> list[NewsItem]:
    out = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return out
    for it in root.iter("item"):
        try:
            pub = _utc(parsedate_to_datetime(it.findtext("pubDate") or ""))
        except (TypeError, ValueError):
            continue  # no usable timestamp -> unusable for point-in-time analysis
        src = (it.findtext("source") or "").strip() or ("Cointelegraph" if provider == "cointelegraph" else "")
        title = clean_title(it.findtext("title") or "", src)
        link = (it.findtext("link") or "").strip()
        if title and link:
            out.append(NewsItem(title, link, src, pub, provider))
    return out


def parse_gdelt(data: dict) -> list[NewsItem]:
    out = []
    for a in (data or {}).get("articles") or []:
        try:
            seen = datetime.strptime(a["seendate"], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)  # when GDELT first saw the article
        except (KeyError, ValueError):
            continue
        if a.get("title") and a.get("url"):
            out.append(NewsItem(re.sub(r"\s+", " ", a["title"]).strip(), a["url"], a.get("domain", ""), seen, "gdelt"))
    return out


# ------------------------------------------------------------------ providers
class NewsClient:
    """Rate limits are part of the design: Google News answers HTTP 503 to bursts, so requests are spaced, and after a failure a provider
    rests for COOLDOWN seconds instead of being hammered (callers then fall back to the other providers and the cache)."""

    MIN_INTERVAL = {"google": 3.0, "gdelt": 5.5, "cointelegraph": 1.0}  # seconds between requests to the same provider
    COOLDOWN = 900

    def __init__(self, transport=None, sleep=asyncio.sleep, clock=time.monotonic):
        self._sleep, self._clock = sleep, clock
        self._last: dict[str, float] = {}
        self._cool_until: dict[str, float] = {}
        self._lock = asyncio.Lock()
        self.google = ApiClient("https://news.google.com", transport=transport, timeout=20, max_retries=2)
        self.cointelegraph = ApiClient("https://cointelegraph.com", transport=transport, timeout=20, max_retries=2)
        self.gdelt = ApiClient("https://api.gdeltproject.org", transport=transport, timeout=25, max_retries=1)

    async def aclose(self):
        for c in (self.google, self.cointelegraph, self.gdelt):
            await c.aclose()

    async def _paced(self, provider: str, call):
        """Serialise + space requests per provider; skip a provider that is cooling down after an error."""
        async with self._lock:
            if self._clock() < self._cool_until.get(provider, 0):
                raise RuntimeError(f"{provider} is cooling down after an error (rate limit)")
            wait = self.MIN_INTERVAL.get(provider, 0) - (self._clock() - self._last.get(provider, -1e9))
            if wait > 0:
                await self._sleep(wait)
            try:
                return await call()
            except Exception:
                self._cool_until[provider] = self._clock() + self.COOLDOWN
                raise
            finally:
                self._last[provider] = self._clock()

    async def _google(self, query: str, days: int, as_of: datetime | None = None) -> list[NewsItem]:
        window = f"when:{days}d" if as_of is None else f"after:{(as_of - timedelta(days=days)).date()} before:{(as_of + timedelta(days=1)).date()}"  # historical: explicit dates
        return parse_rss(await self.google.get_text("/rss/search", {"q": f"{query} {window}", "hl": "en-US", "gl": "US", "ceid": "US:en"}), "google")

    async def _cointelegraph(self) -> list[NewsItem]:
        return parse_rss(await self.cointelegraph.get_text("/rss"), "cointelegraph")

    async def _gdelt(self, query: str, days: int, as_of: datetime | None = None) -> list[NewsItem]:
        win = {"timespan": f"{days}d"} if as_of is None else {"startdatetime": (as_of - timedelta(days=days)).strftime("%Y%m%d%H%M%S"), "enddatetime": as_of.strftime("%Y%m%d%H%M%S")}
        return parse_gdelt(await self.gdelt.get("/api/v2/doc/doc", {"query": query, "mode": "artlist", "format": "json", "maxrecords": 25, "sort": "datedesc", **win}))

    async def fetch(self, market: dict, providers: list[str], lookback_days: int = 7, max_items: int = 8, as_of: datetime | None = None) -> tuple[list[NewsItem], list[str]]:
        """Headlines about a market from the chosen providers, newest first. Never raises: failures are returned as messages.
        With as_of set (a past moment) the providers are asked for that explicit date window; Cointelegraph's feed only shows the latest items."""
        hist = as_of is not None and _utc(as_of) < datetime.now(timezone.utc) - timedelta(hours=12)
        as_of = _utc(as_of) if as_of else datetime.now(timezone.utc)
        query, terms, errors, items = build_query(market), key_terms(market), [], []
        if not query:
            return [], ["could not derive a search query from this market"]
        for p in providers:
            try:
                if p == "google":
                    items += await self._paced(p, lambda: self._google(query, lookback_days, as_of if hist else None))
                elif p == "gdelt":
                    items += await self._paced(p, lambda: self._gdelt(query, lookback_days, as_of if hist else None))
                elif p == "cointelegraph" and not hist:  # its feed has no date window: in a backtest it would show today's news
                    items += [i for i in await self._paced(p, self._cointelegraph) if relevant(i, terms)]
            except Exception as e:
                errors.append(f"{p}: {type(e).__name__}: {str(e)[:100]}")
        return select(items, terms, lookback_days, max_items, as_of), errors


def select(items: list[NewsItem], terms: list[str], lookback_days: int, max_items: int, as_of: datetime) -> list[NewsItem]:
    """Point-in-time selection: not from the future, not older than the window, relevant, de-duplicated, newest first."""
    seen, out = set(), []
    for i in sorted(items, key=lambda x: x.published_at, reverse=True):
        if i.published_at > as_of or i.published_at < as_of - timedelta(days=lookback_days) or not relevant(i, terms) or _LEAK.search(i.title):
            continue
        key = re.sub(r"[^a-z0-9]+", " ", i.title.lower()).strip()[:90]
        if key in seen:
            continue
        seen.add(key)
        out.append(i)
        if len(out) >= max_items:
            break
    return out


def dumps(items: list[NewsItem]) -> list[dict]:
    return [i.to_json() for i in items]


__all__ = ["NewsClient", "NewsItem", "build_query", "key_terms", "key_phrases", "parse_rss", "parse_gdelt", "relevant", "select", "dumps", "json", "quote_plus"]
