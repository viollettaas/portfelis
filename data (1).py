"""Kainos, valiutų kursai ir akcijų paieška iš Yahoo Finance."""
from __future__ import annotations

import datetime as dt
import time
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

import requests

VILNIUS = ZoneInfo("Europe/Vilnius")
YAHOO = "https://query1.finance.yahoo.com"
HEADERS = {"User-Agent": "Mozilla/5.0"}


class DataError(Exception):
    """Klaida, kurios tekstą saugu rodyti naudotojui (jame nėra API rakto)."""


def _fetch_chart(ticker: str, params: dict | None = None) -> dict | None:
    for attempt in range(3):
        try:
            r = requests.get(f"{YAHOO}/v8/finance/chart/{ticker}", params=params or {"range": "1mo", "interval": "1d"},
                             headers=HEADERS, timeout=15)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return r.json()["chart"]["result"][0]
        except (requests.RequestException, KeyError, TypeError, IndexError, ValueError):
            if attempt < 2:
                time.sleep(1 + attempt)
    return None


def parse_quote(result: dict) -> dict:
    """Naujausia kaina, taip pat ir biržai dar dirbant. „previous“ – ankstesnės prekybos dienos uždarymo kaina."""
    meta = result["meta"]
    tz = ZoneInfo(meta.get("exchangeTimezoneName") or "America/New_York")
    day = lambda ts: dt.datetime.fromtimestamp(ts, tz).date()
    price, moment = float(meta["regularMarketPrice"]), meta["regularMarketTime"]
    closes = (result.get("indicators", {}).get("quote") or [{}])[0].get("close") or []
    earlier = [c for ts, c in zip(result.get("timestamp") or [], closes) if c is not None and day(ts) < day(moment)]
    previous, currency = earlier[-1] if earlier else None, meta.get("currency") or ""
    if currency == "GBp":  # Londono biržos kainos skelbiamos pensais
        price, previous, currency = price / 100, previous / 100 if previous else None, "GBP"
    return {"price": price, "previous": previous, "currency": currency, "time": dt.datetime.fromtimestamp(moment, VILNIUS)}


def fetch_quotes(tickers: list[str]) -> dict[str, dict]:
    """Naujausios kainos. Akcijų, kurių gauti nepavyko, atsakyme nėra."""
    def one(ticker: str) -> dict | None:
        try:
            return parse_quote(_fetch_chart(ticker) or {})
        except (KeyError, TypeError, IndexError, ValueError):
            return None
    with ThreadPoolExecutor(max_workers=6) as pool:
        return {t: q for t, q in zip(tickers, pool.map(one, tickers)) if q}


def parse_search(body: dict) -> list[dict]:
    return [{"ticker": q["symbol"], "name": q.get("longname") or q.get("shortname") or q["symbol"], "exchange": q.get("exchDisp") or ""}
            for q in body.get("quotes") or [] if q.get("symbol") and q.get("quoteType") in ("EQUITY", "ETF")]


def search_stocks(query: str) -> list[dict]:
    """Paieška pagal pavadinimą ar simbolį visose Yahoo žinomose biržose."""
    try:
        r = requests.get(f"{YAHOO}/v1/finance/search", params={"q": query, "quotesCount": 10, "newsCount": 0}, headers=HEADERS, timeout=15)
        r.raise_for_status()
        return parse_search(r.json())
    except (requests.RequestException, ValueError):
        raise DataError("Paieška dabar neveikia: Yahoo Finance neatsako.") from None


def parse_dividends(result: dict) -> dict:
    """Išmokos vienai akcijai. Data – ex-dividendų diena: dividendą gauna tie, kas akciją nusipirko anksčiau."""
    meta = result["meta"]
    tz = ZoneInfo(meta.get("exchangeTimezoneName") or "America/New_York")
    currency, unit = meta.get("currency") or "", 1
    if currency == "GBp":  # Londono biržos dividendai skelbiami pensais
        currency, unit = "GBP", 100
    events = ((result.get("events") or {}).get("dividends") or {}).values()
    paid = sorted((dt.datetime.fromtimestamp(d["date"], tz).date(), float(d["amount"]) / unit) for d in events)
    return {"currency": currency, "paid": paid}


def fetch_dividends(since: dict[str, dt.date]) -> dict[str, dict]:
    """Dividendai nuo nurodytos datos. Akcijų, kurių gauti nepavyko, atsakyme nėra."""
    def one(item: tuple[str, dt.date]) -> dict | None:
        ticker, start = item
        first = int(dt.datetime.combine(start - dt.timedelta(days=7), dt.time(), dt.timezone.utc).timestamp())
        try:
            return parse_dividends(_fetch_chart(ticker, {"period1": first, "period2": int(time.time()) + 86400,
                                                         "interval": "1d", "events": "div"}) or {})
        except (KeyError, TypeError, IndexError, ValueError):
            return None
    with ThreadPoolExecutor(max_workers=6) as pool:
        return {t: d for t, d in zip(since, pool.map(one, since.items())) if d}


def fetch_fx(currencies: list[str]) -> dict[str, float]:
    """Kiek valiutos vienetų kainuoja 1 USD. Meta DataError, jei kurio nors kurso gauti nepavyko."""
    wanted = sorted(set(currencies) - {"USD", ""})
    quotes = fetch_quotes([f"{c}=X" for c in wanted])
    if len(quotes) < len(wanted):
        raise DataError("Valiutų kursų Yahoo Finance dabar neduoda.")
    return {"USD": 1.0} | {c: quotes[f"{c}=X"]["price"] for c in wanted}
