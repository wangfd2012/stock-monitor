"""Read-only IVP groups and fixed valuation thresholds."""
import json
import re
from datetime import datetime
from functools import lru_cache

import market

CONFIG = market.ROOT / "data" / "ivp.json"


@lru_cache(maxsize=1)
def valuation_config(_modified):
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def local_valuations():
    try:
        modified = CONFIG.stat().st_mtime_ns
    except FileNotFoundError:
        return {}
    return valuation_config(modified)


def valuation_for(code):
    return local_valuations().get(code, {})


def sector_peers(code):
    config = local_valuations()
    sector = config.get(code, {}).get("sector")
    peers = [peer for peer, item in config.items() if peer != code and item.get("sector") == sector] if sector else []
    return sector, peers


def tq_prices(codes):
    response = market.post_tq("get_market_data", {
        "stock_list": codes, "period": "1m", "count": 2,
        "dividend_type": "none", "fill_data": False,
    }, timeout=1.2)
    quotes = {}
    for code in codes:
        data = (response.get("Value") or {}).get(code) or {}
        for day, clock, close, volume in zip(*(data.get(key, ()) for key in ("Date", "Time", "Close", "Volume"))):
            digits = str(clock)
            if re.fullmatch(r"\d{5,6}", digits):
                digits = digits.zfill(6)[:4]
            date_text = str(day).replace("-", "")
            price = market.number(close)
            try:
                as_of = datetime.strptime(date_text + digits.zfill(4), "%Y%m%d%H%M").replace(tzinfo=market.CN)
            except ValueError:
                continue
            if price and price > 0 and (market.number(volume) or 0) > 0:
                quotes[code] = {"price": price, "time": as_of, "source": market.TDX + " 1分"}
    return quotes


def public_prices(codes):
    tickers = {exchange.lower() + digits: code for code in codes for digits, exchange in (code.split("."),)}
    raw = market.request(market.TENCENT_QUOTE + ",".join(tickers), encoding="gb18030", timeout=3)
    quotes = {}
    for segment in raw.split(";"):
        head, sep, text = segment.strip().partition('="')
        ticker = head.removeprefix("v_")
        fields = text.split('"', 1)[0].split("~")
        if not sep or ticker not in tickers or len(fields) <= 30 or fields[2] != ticker[2:]:
            continue
        price = market.number(fields[3])
        try:
            as_of = datetime.strptime(fields[30], "%Y%m%d%H%M%S").replace(tzinfo=market.CN)
        except ValueError:
            continue
        if price and price > 0 and (market.number(fields[6]) or 0) > 0:
            quotes[tickers[ticker]] = {"price": price, "time": as_of, "source": market.TENCENT}
    return quotes


def local_price(code):
    bars = market.safe_call(market.local_bars, code, "day")
    if not bars:
        return None
    row = bars["rows"][-1]
    as_of = datetime.fromisoformat(row["t"]).replace(hour=15, tzinfo=market.CN)
    return {"price": row["c"], "time": as_of, "source": bars["source"]}


def is_current(quote, stamp):
    if not quote or quote["source"] == market.LOCAL:
        return False
    # The native one-minute bar can carry the end time of the minute still in progress.
    return -60 <= (stamp - quote["time"]).total_seconds() <= 120


def price_state(config, quote, stamp):
    if "fair" not in config:
        return config.get("valuation", "待估值"), None
    if not market.market_open(stamp):
        return "休市", None
    if not is_current(quote, stamp):
        return "等待盘中报价", None
    price = quote["price"]
    if price <= config["value"]:
        return "重点价值买入机会", 70
    if price <= config["entry"]:
        return "考虑首次建仓", 85
    if price <= config["fair"]:
        return "重新研究", 100
    return "高于合理价", None


def report(source_mode):
    config = local_valuations()
    groups = market.ivp_watchlists()
    codes = list(dict.fromkeys(code for group in groups for code in group["codes"]))
    warning_codes = next(group["codes"] for group in groups if group["id"] == "IVPWARN")
    watched = [code for code in warning_codes if "fair" in config.get(code, {})]
    quotes = (market.safe_call(tq_prices, watched) or {}) if watched else {}
    stamp = market.now_cn()
    if source_mode == "mixed":
        missing = [code for code in watched if not is_current(quotes.get(code), stamp)]
        public = (market.safe_call(public_prices, missing) or {}) if missing else {}
        for code, quote in public.items():
            if code not in quotes or quote["time"] > quotes[code]["time"]:
                quotes[code] = quote
    stamp = market.now_cn()
    rows = []
    for code in codes:
        item = config.get(code, {})
        quote = None
        if code in watched:
            remote = quotes.get(code)
            if is_current(remote, stamp):
                quote = remote
            else:
                local = local_price(code)
                quote = max((p for p in (remote, local) if p), key=lambda p: p["time"], default=None)
        status, level = price_state(item, quote, stamp) if code in watched else (item.get("valuation", "未启用"), None)
        current = bool(quote and is_current(quote, stamp) and market.market_open(stamp))
        rows.append({
            **item, "code": code, "name": market.terminal_name(code) or item.get("name") or code,
            "status": status, "level": level,
            "quote": {**quote, "time": quote["time"].isoformat(timespec="seconds"), "current": current} if quote else None,
        })
    return {"groups": groups, "rows": rows, "marketOpen": market.market_open(stamp)}
