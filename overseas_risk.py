"""Read-only US closing data for A-share risk context."""
import csv
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta
from io import StringIO
from zoneinfo import ZoneInfo

import buy_signal
import intraday_strategies
import market

EASTERN = ZoneInfo("America/New_York")
VIX_URL = "https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv"
FRED_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv"
LABELS = {"vix": "恐慌指数 VIX", "nasdaq": "纳斯达克综合", "sp500": "标普 500"}
SOURCES = {"vix": "Cboe", "nasdaq": "Nasdaq / FRED", "sp500": "S&P DJI / FRED"}
TTL = 300
STUDY_DAYS = 3 * 365
BANDS = ("全部样本", "低于 20", "20 至低于 30", "30 及以上")

# Official NYSE schedule currently published through 2028.
HOLIDAYS = {
    2026: "01-01 01-19 02-16 04-03 05-25 06-19 07-03 09-07 11-26 12-25",
    2027: "01-01 01-18 02-15 03-26 05-31 06-18 07-05 09-06 11-25 12-24",
    2028: "01-17 02-21 04-14 05-29 06-19 07-04 09-04 11-23 12-25",
}
EARLY = {"2026-11-27", "2026-12-24", "2027-11-26", "2028-07-03", "2028-11-24"}


def is_session(day):
    schedule = HOLIDAYS.get(day.year)
    return bool(schedule is not None and day.weekday() < 5 and day.isoformat()[5:] not in schedule.split())


def latest_session(stamp):
    eastern = stamp.astimezone(EASTERN)
    if eastern.year not in HOLIDAYS:
        return None
    day = eastern.date()
    if eastern.time() < close_cutoff(day.isoformat()):
        day -= timedelta(days=1)
    return session_on_or_before(day)


def close_cutoff(day):
    # Wait past the regular VIX close, including early-close days.
    return time(13 if day in EARLY else 16, 20)


def domestic_tape(stock_feed, broad_feed, name, stamp, market_open, ready):
    """Compare the current stock and its exchange benchmark at one settled time."""
    pending = {"state": "pending", "benchmark": name, "live": False}
    if not stock_feed or not broad_feed or (market_open and
                                            (not ready or broad_feed.get("mode") == "cache")):
        return pending
    stock = buy_signal.indexed(buy_signal.closed_rows(stock_feed, stamp))
    broad = buy_signal.indexed(buy_signal.closed_rows(broad_feed, stamp))
    dates = sorted(set(stock).union(broad))
    day, slot = buy_signal.signal_window(stamp, market_open, dates)
    if slot < 5:
        return pending
    prior = next((value for value in reversed(dates) if value < day), None)
    stock_move = buy_signal.session_move(stock, day, prior, slot)
    broad_move = buy_signal.session_move(broad, day, prior, slot)
    stock_day = stock.get(day, {})
    expected = buy_signal.SLOTS[:slot // 5]
    if stock_move is None or broad_move is None or not all(point in stock_day for point in expected):
        return pending
    vwap = intraday_strategies.vwap([stock_day[point] for point in expected])
    if vwap is None:
        return pending
    price = stock_day[slot]["c"]
    above = price > vwap
    state = "strong" if broad_move >= 0.5 - 1e-9 and stock_move > 0 and above else (
        "weak" if broad_move <= -0.5 + 1e-9 and stock_move < 0 and price < vwap else "mixed")
    as_of = datetime.fromisoformat(day + " " + buy_signal.slot_label(slot)).replace(tzinfo=stamp.tzinfo)
    return {"state": state, "benchmark": name, "benchmarkMove": broad_move, "stockMove": stock_move,
            "vwap": vwap, "price": price, "live": market_open, "asOf": as_of.isoformat(timespec="seconds")}


def session_on_or_before(day):
    for _ in range(8):
        if is_session(day):
            return day.isoformat()
        day -= timedelta(days=1)
    return None


def collect(rows):
    return {"mode": "online", "rows": sorted(rows, key=lambda row: row["t"])[-1100:]} if rows else None


def cboe():
    text = market.request(VIX_URL, timeout=5)
    rows = []
    for row in csv.DictReader(StringIO(text)):
        value = market.number(row.get("CLOSE"))
        if value is not None and value > 0:
            stamp = datetime.strptime(row["DATE"], "%m/%d/%Y").date().isoformat()
            rows.append({"t": stamp, "vix": value})
    return collect(rows)


def fred(stamp):
    query = {"id": "SP500,NASDAQCOM", "cosd": (stamp.date() - timedelta(days=STUDY_DAYS + 30)).isoformat()}
    text = market.request(FRED_URL, query=query, timeout=5)
    rows = []
    for row in csv.DictReader(StringIO(text)):
        stamp = date.fromisoformat(row.get("observation_date") or row.get("DATE")).isoformat()
        nasdaq, sp500 = market.number(row.get("NASDAQCOM")), market.number(row.get("SP500"))
        if nasdaq or sp500:
            rows.append({"t": stamp, "nasdaq": nasdaq, "sp500": sp500})
    return collect(rows)


def summary(key, group, target, previous_target):
    eligible = [(row["t"], row[key]) for row in (group or {}).get("rows", ())
                if row.get(key) and (not target or row["t"] <= target) and is_session(date.fromisoformat(row["t"]))]
    base = {"key": key, "label": LABELS[key], "source": SOURCES[key], "state": "missing"}
    if not eligible:
        return base
    day, close = eligible[-1]
    previous_day, previous = eligible[-2] if len(eligible) > 1 else (None, None)
    return {**base, "date": day, "close": close, "previousDate": previous_day,
            "state": "current" if day == target else "older", "cached": group["mode"] == "cache",
            "comparable": previous_day is not None and previous_day == previous_target,
            "change": close - previous if key == "vix" and previous else
                      (close / previous - 1) * 100 if previous else None}


def assess(metrics):
    vix = metrics[0]
    equity = [item for item in metrics[1:] if item["state"] == "current"]
    if vix["state"] != "current" or not equity:
        return ("pending", "外盘收盘数据待核对", "等到预期交易日的 VIX 和至少一项美股指数更新后再判断。")
    sharp_rise = vix.get("comparable") and vix["change"] >= 3
    drop = sum(1 for item in equity if item.get("comparable") and item["change"] <= -1)
    if vix["close"] >= 30 or (sharp_rise and drop):
        return ("high", "外盘压力升高", "新增仓位先等 A 股日线收盘复核，再评估买入条件。")
    if vix["close"] >= 20 or sharp_rise or drop >= 2:
        return ("elevated", "外盘波动偏高", "新增仓位前多核对一次 A 股趋势和估值，留意开盘后的波动。")
    return ("normal", "外盘压力未见升高", "按 A 股自身趋势和估值条件继续复核。")


def band(level):
    return 1 if level < 20 else 2 if level < 30 else 3


def direction_marker(level, points, equity_change):
    if (level >= 30 or points >= 3) and equity_change <= -1 + 1e-9:
        return "pressure"
    if level < 30 and points <= -3 and equity_change >= 1 - 1e-9:
        return "relief"
    return None


def current_marker(metrics):
    vix = metrics[0]
    if vix["state"] != "current" or not vix.get("comparable"):
        return None
    benchmark = next((item for item in reversed(metrics[1:])
                      if item["state"] == "current" and item.get("comparable")), None)
    if not benchmark:
        return None
    tone = direction_marker(vix["close"], vix["change"], benchmark["change"])
    if not tone:
        return None
    return {"tone": tone, "label": "风险升温" if tone == "pressure" else "恐慌缓解观察",
            "date": vix["date"], "vixChange": vix["change"], "benchmark": benchmark["label"],
            "benchmarkChange": benchmark["change"]}


def frequencies(results):
    return {"count": len(results), "up": sum(value > 0 for value in results),
            "down": sum(value < 0 for value in results)}


def history(vix, equity, target):
    if not (vix and equity and target):
        return [], None
    levels = {row["t"]: row["vix"] for row in vix["rows"] if row["t"] <= target}
    traded = [row for row in equity["rows"] if row["t"] <= target]
    series = []
    for index, close in enumerate(traded):
        day = close["t"]
        level = levels.get(day)
        if level is None:
            continue
        point = {"t": day, "vix": level}
        if index:
            prior = traded[index-1]
            prior_level = levels.get(prior["t"])
            benchmark = next((key for key in ("sp500", "nasdaq") if prior.get(key) and close.get(key)), None)
            if prior_level is not None and benchmark:
                change = (close[benchmark] / prior[benchmark] - 1) * 100
                point["mark"] = direction_marker(level, level - prior_level, change)
        series.append(point)

    # Keep one sequence of US equity trading sessions for both forward horizons.
    # A missing price removes the observation, never shifts the measurement date.
    cutoff = (date.fromisoformat(target) - timedelta(days=STUDY_DAYS)).isoformat()
    results = {key: {window: [] for window in ("sp5", "sp20", "vix5")} for key in range(len(BANDS))}
    start = end = None
    for i, close in enumerate(traded):
        day = close["t"]
        level = levels.get(day)
        if day < cutoff or level is None or not close.get("sp500") or i+5 >= len(traded):
            continue
        horizon5 = traded[i+5]
        sample = {}
        if horizon5.get("sp500"):
            sample["sp5"] = horizon5["sp500"] - close["sp500"]
        if horizon5["t"] in levels:
            sample["vix5"] = levels[horizon5["t"]] - level
        if i+20 < len(traded) and traded[i+20].get("sp500"):
            sample["sp20"] = traded[i+20]["sp500"] - close["sp500"]
        if not sample:
            continue
        start = start or day
        end = day
        for group in (0, band(level)):
            for key, value in sample.items():
                results[group][key].append(value)
    buckets = [{"label": label, **{key: frequencies(values) for key, values in results[i].items()}}
               for i, label in enumerate(BANDS)]
    study = {"start": start, "end": end, "outcomesThrough": traded[-1]["t"] if traded else None,
             "buckets": buckets, "minCount": 30}
    return series[-60:], study


def report(stamp, public=False):
    target = latest_session(stamp)
    available = (datetime.combine(date.fromisoformat(target), close_cutoff(target), EASTERN).astimezone(market.CN)
                 if target else None)
    starting = {"target": target, "checked": stamp.isoformat(timespec="seconds"), "public": public,
                "availableAfter": available.isoformat(timespec="seconds") if available else None}
    if not public:
        return {**starting, "metrics": [], "state": "disabled", "label": "通达信外盘数据未接通",
                "note": "可开启「外盘公开收盘」读取 Cboe 和 FRED。"}
    with ThreadPoolExecutor(max_workers=2) as sources:
        vix_job = sources.submit(market.with_cache, "overseas-vix-close-v2", TTL, lambda: market.safe_call(cboe))
        fred_job = sources.submit(market.with_cache, "overseas-equity-close-v2", TTL, lambda: market.safe_call(fred, stamp))
        vix, equity = vix_job.result(), fred_job.result()
    previous = session_on_or_before(date.fromisoformat(target) - timedelta(days=1)) if target else None
    metrics = [summary("vix", vix, target, previous), summary("nasdaq", equity, target, previous),
               summary("sp500", equity, target, previous)]
    state, label, note = assess(metrics)
    if not target:
        note = "等待核对交易日历后应用外盘风险。"
    series, study = history(vix, equity, target)
    marker = current_marker(metrics)
    if series and series[-1]["t"] == target:
        series[-1]["mark"] = marker["tone"] if marker else None
    return {**starting, "metrics": metrics, "state": state, "label": label, "note": note,
            "marker": marker, "series": series, "study": study}
