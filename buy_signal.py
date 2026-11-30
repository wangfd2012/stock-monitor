"""Evaluate the user rule with synchronized 5m observations and selected-cycle trends."""
from bisect import bisect_right
from datetime import datetime, timedelta
from statistics import median

import analytics
from overnight import confirmed

BENCHMARKS = {"bond": ("511260.SH", "十年国债 ETF"), "bank": ("512800.SH", "中证银行 ETF")}
TREND_FIELDS = {"KDJ": ("k", "d"), "MACD": ("macd",), "BBI": ("bbi",), "BOLL": ("mb",)}
NEEDED = 3
CLOSE_SLOT = 240
SLOTS = tuple(range(5, CLOSE_SLOT + 1, 5))
BAR_SETTLE = timedelta(seconds=6)


def recorded_at(group, now):
    return min(datetime.fromisoformat(group["fetched"]), now) if group and group.get("fetched") else now


def closed_rows(group, now):
    checked = recorded_at(group, now) - BAR_SETTLE
    return [row for row in group["rows"] if analytics.trading_minute(row) in SLOTS and
            row["t"][:10] <= checked.date().isoformat() and not analytics.incomplete(row, checked, "5m")] if group else []


def indexed(rows):
    days = analytics.daily_sessions(rows)
    return {date: {analytics.trading_minute(row): row for row in session} for date, session in days.items()}


def trending(before, after):
    directions = dict.fromkeys(TREND_FIELDS)
    if before and after:
        for key, names in TREND_FIELDS.items():
            if all(before[name] is not None and after[name] is not None for name in names):
                directions[key] = all(after[name] > before[name] for name in names)
    return directions


class TechnicalBars:
    def __init__(self, rows, period, checked, sessions):
        self.period = period
        self.ends = []
        self.points = []
        self.expected = sorted({analytics.bar_end(date, period) for date in sessions}) if period in ("week", "month") else []
        settled = checked.replace(tzinfo=None) - BAR_SETTLE
        previous = None
        for row in rows:
            end = analytics.bar_end(row["t"], period)
            if end > settled:
                continue
            self.ends.append(end)
            self.points.append({"bar": row["t"], "previous": previous["t"] if previous else None,
                                "directions": trending(previous, row)})
            previous = row

    def at(self, date, prior, slot):
        time = slot_label(slot) or "09:30"
        cutoff = datetime.fromisoformat(f"{date} {time}")
        index = bisect_right(self.ends, cutoff) - 1
        if index < 0:
            return None
        point_end = self.ends[index]
        if self.period in ("week", "month"):
            known = bisect_right(self.expected, cutoff) - 1
            if known >= 0 and point_end < self.expected[known]:
                return None
        elif self.period == "day":
            expected_day = date if slot == CLOSE_SLOT else prior
            if expected_day and point_end.date().isoformat() != expected_day:
                return None
        else:
            interval = int(self.period[:-1])
            end_slot = slot // interval * interval
            expected_day = date if end_slot else prior
            if expected_day:
                expected_time = slot_label(end_slot) or "15:00"
                if point_end != datetime.fromisoformat(f"{expected_day} {expected_time}"):
                    return None
        return self.points[index]


def move(before, current):
    if before and before > 0 and current is not None:
        return (current - before) / before * 100
    return None


def session_move(feed, date, prior, slot):
    row = feed.get(date, {}).get(slot)
    last = feed.get(prior, {}).get(CLOSE_SLOT)
    return move(last["c"], row["c"]) if row and last else None


def session_volume(session, slot):
    prefix = SLOTS[:slot // 5]
    if all(point in session for point in prefix):
        return sum(session[point]["v"] for point in prefix)
    return None


def evaluate(stock, proxies, technical, date, prior, slot):
    session = stock.get(date, {})
    price = session_move(stock, date, prior, slot)
    volume = move(session_volume(stock.get(prior, {}), slot), session_volume(session, slot))
    point = technical.at(date, prior, slot)
    directions = point["directions"] if point else dict.fromkeys(TREND_FIELDS)
    up = sum(value is True for value in directions.values())
    unknown = sum(value is None for value in directions.values())
    trend_gate = True if up >= NEEDED else False if up + unknown < NEEDED else None
    benchmarks = {kind: session_move(feed, date, prior, slot) for kind, feed in proxies.items()}
    gates = {"price": price > 0 if price is not None else None,
             "volume": volume > 0 if volume is not None else None,
             "technical": trend_gate,
             **{kind: value < 0 if value is not None else None for kind, value in benchmarks.items()}}
    return {"price": price, "volume": volume, "directions": directions, "up": up,
            "technicalBar": point["bar"] if point else None, "technicalPrevious": point["previous"] if point else None,
            "benchmarkMoves": benchmarks, "gates": gates, "matched": all(value is True for value in gates.values())}


def historical(stock, proxies, technical, dates, daily, now):
    coverage = triggers = 0
    opening, closing = [], []
    checked = recorded_at(daily, now)
    daily_rows = {row["t"]: row for row in daily["rows"] if confirmed(row, checked)} if daily and daily["adjusted"] else {}
    for index, (prior, date) in enumerate(zip(dates, dates[1:]), start=1):
        session = stock.get(date, {})
        feeds = (stock, *proxies.values())
        if (not all(len(feed.get(date, {})) == len(SLOTS) and CLOSE_SLOT in feed.get(prior, {}) for feed in feeds)
                or len(stock.get(prior, {})) != len(SLOTS)):
            continue
        first = technical.at(date, prior, SLOTS[0])
        if not first or any(value is None for value in first["directions"].values()):
            continue
        coverage += 1
        # Use the first signal with a later bar in that session. Later conditions
        # cannot change the time of a signal or the rule used to select it.
        entry_slot = next((slot + 5 for slot in SLOTS[:-1]
                           if evaluate(stock, proxies, technical, date, prior, slot)["matched"]), None)
        if entry_slot is None:
            continue
        triggers += 1
        if index + 1 >= len(dates) or date not in daily_rows or session[entry_slot]["v"] <= 0:
            continue
        next_day = daily_rows.get(dates[index+1])
        # An adjusted next daily bar alone is insufficient if that symbol did not trade.
        if not next_day or next_day["v"] <= 0:
            continue
        entry = session[entry_slot]["c"] / session[CLOSE_SLOT]["c"] * daily_rows[date]["c"]
        opening.append(move(entry, next_day["o"]))
        closing.append(move(entry, next_day["c"]))
    result = {"days": coverage, "triggers": triggers, "resolved": len(closing)}
    if closing:
        result.update({"upCount": sum(item > 0 for item in closing),
                       "openMedian": median(opening), "closeMedian": median(closing)})
    return result


def cutoff(now):
    # The vendor can return an in-progress bar labeled with its scheduled end.
    ready = now - BAR_SETTLE
    minute = ready.hour * 60 + ready.minute
    if minute < 13 * 60:
        return max(0, min(120, (minute - 570) // 5 * 5))
    return 120 + min(120, (minute - 780) // 5 * 5)


def slot_label(slot):
    if not slot:
        return None
    minute = 570 + slot if slot <= 120 else 780 + slot - 120
    return f"{minute//60:02d}:{minute%60:02d}"


def signal_window(now, market_open, sessions):
    today = now.date().isoformat()
    latest = max((day for day in sessions if day <= today), default=today)
    if market_open or latest == today:
        return today, cutoff(now)
    return latest, CLOSE_SLOT


def report(eligible, stock_feed, benchmark_feeds, daily, now, market_open, *, period, chart_rows, chart_checked,
           sessions=(), include_history=True):
    if not eligible:
        return {"eligible": False}
    stock_rows = closed_rows(stock_feed, now)
    proxy_rows = {kind: closed_rows(benchmark_feeds.get(kind), now) for kind in BENCHMARKS}
    stock = indexed(stock_rows)
    proxies = {kind: indexed(rows) for kind, rows in proxy_rows.items()}
    stock_sessions = set(stock).union(sessions)
    known_sessions = stock_sessions.union(*proxies.values())
    if daily:
        stock_sessions.update(row["t"] for row in daily["rows"])
        known_sessions.update(stock_sessions)
    technical = TechnicalBars(chart_rows, period, min(chart_checked, now), known_sessions)
    date, slot = signal_window(now, market_open, stock_sessions)
    aligned = slot in stock.get(date, {})
    inputs = [("个股 5 分钟线", stock_rows, aligned)]
    inputs.extend((BENCHMARKS[kind][1], rows, slot in proxies[kind].get(date, {})) for kind, rows in proxy_rows.items())
    missing = [{"name": name, "latest": rows[-1]["t"] if rows else None}
               for name, rows, ready in inputs if slot and not ready]
    calendar = sorted(known_sessions)
    prior = next((day for day in reversed(calendar) if day < date), None)
    current = evaluate(stock, proxies, technical, date, prior, slot)
    moves = current.pop("benchmarkMoves")
    benchmarks = []
    for kind, (code, name) in BENCHMARKS.items():
        group = benchmark_feeds.get(kind)
        benchmarks.append({"kind": kind, "code": code, "name": name, "change": moves[kind],
                           "source": group["source"] if group else None, "mode": group["mode"] if group else None})
    available = all(value is not None for value in current["gates"].values())
    return {**current, "eligible": True, "date": date, "through": slot_label(slot) if aligned else None,
            "expectedThrough": slot_label(slot), "missingFeeds": missing, "previousDate": prior,
            "live": market_open and aligned and not missing, "available": available, "benchmarks": benchmarks,
            "needed": NEEDED, "technicalPeriod": period,
            "history": historical(stock, proxies, technical, calendar, daily, now) if include_history else None}
