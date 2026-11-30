"""Multi-period technical evidence, conditional frequencies, and style proxies."""
from datetime import datetime
from statistics import fmean

import analytics
import buy_signal

PERIODS = ("1m", "5m", "15m", "30m", "day", "week", "month")
STYLE_REFERENCES = {"tech": "515000.SH", "dividend": "510880.SH"}
MIN_HISTORY = 20


def finished(feed, period, now):
    if not feed:
        return []
    checked = min(buy_signal.recorded_at(feed, now), now) - buy_signal.BAR_SETTLE
    rows = feed["rows"]
    if period in ("15m", "30m"):
        rows = analytics.combine_minutes(rows, int(period[:-1]), checked)
    return [row for row in analytics.indicators(rows, checked, period) if not row["partial"]]


def bias(row):
    indicators = (row["bbi"], row["mb"], row["macd"])
    if any(item is None for item in indicators):
        return "指标样本不足"
    if row["c"] > max(row["bbi"], row["mb"]) and row["macd"] > 0:
        return "偏强"
    if row["c"] < min(row["bbi"], row["mb"]) and row["macd"] < 0:
        return "偏弱"
    return "分歧"


def period_view(period, rows, feed, target_date, through):
    view = {"period": period, "status": "缺少已收线", "asOf": None, "source": None}
    if not rows:
        return view
    last = rows[-1]
    fields = ("c", "v", "vr", "rsi", "bbi", "mb", "up", "dn", "k", "d", "j", "dif", "dea", "macd", "lastPct")
    status = bias(last)
    if period.endswith("m") and target_date:
        requested = analytics.trading_minute({"t": target_date + " " + through}) if through else None
        interval = int(period[:-1])
        expected = (requested // interval) * interval if requested else 0
        actual = analytics.trading_minute(last)
        if last["t"][:10] < target_date or (expected and (actual is None or actual < expected)):
            return {**view, "status": "分时滞后", "historicalAsOf": last["t"],
                    "source": feed["source"], "mode": feed["mode"]}
    return {**view, "status": status, "asOf": last["t"], "source": feed["source"], "mode": feed["mode"],
            "direction": buy_signal.trending(rows[-2], last) if len(rows) > 1 else {},
            **{key: last[key] for key in fields}}


def behavior(row):
    rsi, bbi, ratio = (row[key] for key in ("rsi", "bbi", "vr"))
    if any(value is None for value in (rsi, bbi, ratio)):
        return None
    if rsi >= 70 and ratio >= 1.2:
        return "高位放量（追涨拥挤代理）"
    if rsi <= 30:
        return "低位弱势（抛压代理）"
    if row["c"] > bbi and ratio >= 1.2:
        return "均线之上放量（承接代理）"
    if row["c"] < bbi and ratio >= 1.2:
        return "均线之下放量（抛售代理）"
    return "量价分歧或量能平稳"


def historical_behavior(rows, adjusted):
    valid = [row for row in rows if row["v"] > 0]
    state = behavior(valid[-1]) if valid else None
    sample = []
    for before, after in zip(valid, valid[1:]):
        shape = behavior(before)
        if shape is not None:
            sample.append((before["t"], shape, after["c"] > before["c"]))
    matched = [item for item in sample if state and item[1] == state]
    count = len(matched)
    wins = sum(outcome for _, _, outcome in matched)
    return {"state": state, "asOf": valid[-1]["t"] if valid else None, "count": count, "wins": wins,
            "frequency": wins / count if count >= MIN_HISTORY else None,
            "baseline": sum(result for _, _, result in sample) / len(sample) if len(sample) >= MIN_HISTORY else None,
            "baselineCount": len(sample), "minSamples": MIN_HISTORY,
            "begin": matched[0][0] if matched else None, "end": matched[-1][0] if matched else None,
            "adjusted": adjusted, "outcome": "下一根有成交的已收日线收涨"}


def rotation(feeds, target_date, through, now, market_open):
    daily = {kind: {row["t"]: row for row in finished(feeds.get(kind+"-day"), "day", now)}
             for kind in STYLE_REFERENCES}
    shared = sorted(set(daily["tech"]) & set(daily["dividend"]))
    prior = next((day for day in reversed(shared) if target_date and day < target_date), None)
    output = {"codes": STYLE_REFERENCES, "date": target_date, "through": None, "basis": None, "leader": None,
              "moves": dict.fromkeys(STYLE_REFERENCES), "spread": None, "spread5": None, "switched": None}
    if len(shared) >= 6:
        start, end = shared[-6], shared[-1]
        moves = [buy_signal.move(daily[kind][start]["c"], daily[kind][end]["c"]) for kind in STYLE_REFERENCES]
        if all(value is not None for value in moves):
            output.update(spread5=moves[0]-moves[1], fiveDate=end)

    slot = analytics.trading_minute({"t": target_date + " " + through}) if target_date and through else None
    if prior and slot:
        intraday = {kind: buy_signal.indexed(buy_signal.closed_rows(feeds.get(kind+"-5m"), now))
                    for kind in STYLE_REFERENCES}
        moves = {kind: buy_signal.session_move(feed, target_date, prior, slot) for kind, feed in intraday.items()}
        if all(value is not None for value in moves.values()):
            output.update(moves=moves, through=through, basis="同一收线 5 分钟时点")
    if output["basis"] is None and not market_open and prior and target_date in shared:
        moves = {kind: buy_signal.move(rows[prior]["c"], rows[target_date]["c"]) for kind, rows in daily.items()}
        output.update(moves=moves, through="15:00", basis="同日收盘")
    if output["basis"]:
        tech, dividend = (output["moves"][kind] for kind in STYLE_REFERENCES)
        if tech is not None and dividend is not None:
            output["spread"] = tech - dividend
            output["leader"] = "科技相对占优" if tech > dividend else "红利相对占优" if dividend > tech else "相对持平"
            earlier = next((day for day in reversed(shared) if day < prior), None)
            if earlier:
                prior_tech, prior_dividend = (buy_signal.move(rows[earlier]["c"], rows[prior]["c"]) for rows in daily.values())
                if prior_tech is not None and prior_dividend is not None:
                    prior_spread = prior_tech - prior_dividend
                    output["switched"] = prior_spread * output["spread"] < 0
    return output


def context(feeds, data):
    now = datetime.fromisoformat(data["now"])
    signal = data.get("intradayStrategies") or {}
    target_date = signal.get("date") or (data.get("quote") or {}).get("t", "")[:10]
    through = signal.get("through") or signal.get("expectedThrough")
    keys = {"15m": "5m", "30m": "5m"}
    samples = {period: finished(feeds.get(keys.get(period, period)), period, now) for period in PERIODS}
    series = [period_view(period, samples[period], feeds.get(keys.get(period, period)), target_date, through) for period in PERIODS]
    day = feeds.get("day") or {}
    raw_five = buy_signal.closed_rows(feeds.get("5m"), now)
    sessions = analytics.daily_sessions(raw_five)
    previous = next((row["t"] for row in reversed(samples["day"]) if target_date and row["t"] < target_date), None)
    profiles = []
    hold = analytics.poc_hold([], data["block"], data["decimal"], now, signal.get("expectedThrough"))
    for date in (target_date, previous):
        if date and date in sessions:
            expected = signal.get("expectedThrough") if date == target_date and signal.get("date") else "15:00"
            profile = analytics.tpo_details(sessions[date], data["block"], data["decimal"], now, expected)
            if profile:
                profiles.append({key: profile[key] for key in
                                 ("date", "poc", "vah", "val", "complete", "sessionPoc", "blockMinutes")})
                if date == target_date:
                    hold = profile["pocHold"]
    return {"periods": series, "target": {"date": target_date, "through": through}, "behavior": historical_behavior(samples["day"], bool(day.get("adjusted"))),
            "rotation": rotation(feeds, target_date, through, now, data["marketOpen"]),
            "tpo": profiles, "pocHold": hold}
