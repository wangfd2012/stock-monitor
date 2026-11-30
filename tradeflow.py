"""Summarize public trade batches using the feed's aggressor-side flags."""
import re
from datetime import datetime, timedelta

from analytics import comparison

FIELDS = ("buy", "sell", "other", "buyAmount", "sellAmount", "otherAmount")
OPEN_AUCTION = (9 * 60 + 25) * 60
OPEN = (9 * 60 + 30) * 60
LUNCH = (11 * 60 + 30) * 60
AFTERNOON = 13 * 60 * 60
CLOSE_AUCTION = (14 * 60 + 57) * 60
CLOSE = 15 * 60 * 60
AFTER_HOURS = (15 * 60 + 30) * 60
BUCKET = 5 * 60
TIME = re.compile(r"([01]\d|2[0-3]):([0-5]\d):([0-5]\d)")
EAST_FLAGS = {"2": "buy", "1": "sell"}


def seconds(text):
    match = TIME.fullmatch(text)
    if match:
        hour, minute, second = map(int, match.groups())
        return (hour * 60 + minute) * 60 + second
    return None


def clock_minute(second):
    return f"{second // 3600:02d}:{second // 60 % 60:02d}"


def bucket_end(second):
    # Take each boundary in the new interval, except the two session endpoints.
    if OPEN_AUCTION <= second <= LUNCH:
        return min((max(second, OPEN) // BUCKET + 1) * BUCKET, LUNCH)
    if AFTERNOON <= second <= CLOSE:
        return min((second // BUCKET + 1) * BUCKET, CLOSE)
    return None


def parse_east(details, number):
    records = []
    for line in details:
        if not isinstance(line, str):
            continue
        fields = line.split(",")
        if len(fields) < 5:
            continue
        when, price, lots, matches, flag = fields[:5]
        time = seconds(when)
        price, lots, matches = (number(value) for value in (price, lots, matches))
        if time is None or price is None or lots is None or not (0 < price < 100_000 and 0 < lots < 100_000_000):
            continue
        # The same response contains indicative auction volumes with no executions.
        if not matches or matches < 0 or not (OPEN_AUCTION <= time <= LUNCH or AFTERNOON <= time <= AFTER_HOURS):
            continue
        quantity = round(lots * 100)
        if quantity > 0:
            records.append((time, price, quantity, EAST_FLAGS.get(flag, "other")))
    return sorted(records, key=lambda row: row[0])


def within(value, reference, floor=0):
    return abs(value - reference) <= max(floor, reference * .025)


def east_snapshot(code, details, quote, checked, number, source):
    """The detail response lacks a date. Identify its session against a dated quote."""
    digits, exchange = code.split(".")
    if (str(details.get("code")) != digits or str(details.get("market")) != str(int(exchange == "SH")) or
            str(quote.get("f57")) != digits):
        return None
    records = parse_east(details.get("details") or (), number)
    stamp = number(quote.get("f86"))
    volume = number(quote.get("f47"))
    amount = number(quote.get("f48"))
    precision = number(quote.get("f59"))
    opening = number(quote.get("f46"))
    if not records or not stamp or not volume or not amount or not opening or precision is None or not 0 <= precision <= 4:
        return None
    if not 0 < stamp <= checked.timestamp() + 15:
        return None
    quote_time = datetime.fromtimestamp(stamp, checked.tzinfo)
    quote_second = quote_time.hour * 3600 + quote_time.minute * 60 + quote_time.second
    if quote_time.weekday() >= 5 or records[-1][0] > quote_second + 6:
        return None
    quantity_total = sum(row[2] for row in records)
    amount_total = sum(row[1] * row[2] for row in records)
    if (not within(quantity_total, volume * 100, 1000) or not within(amount_total, amount) or
            abs(records[0][1] - opening / 10**precision) > 0.5 / 10**precision):
        return None

    buckets = {}
    dated = quote_time.date().isoformat()
    latest = None
    for when, price, quantity, side in records:
        end = bucket_end(when)
        if end is None:
            continue
        row = buckets.get(end)
        if row is None:
            row = {"t": dated + " " + clock_minute(end), **dict.fromkeys(FIELDS, 0)}
            buckets[end] = row
        if when < OPEN or when > CLOSE_AUCTION:
            side = "other"
        row[side] += quantity
        row[side + "Amount"] += price * quantity
        latest = when
    if latest is None:
        return None
    as_of = str(timedelta(seconds=latest)).zfill(8)
    return {"date": dated, "asOf": as_of, "through": clock_minute(latest // BUCKET * BUCKET),
            "source": source, "mode": "online", "fetched": checked.isoformat(timespec="seconds"),
            "rows": list(buckets.values())}


def tencent_snapshot(code, text, checked, number, source):
    digits, exchange = code.split(".")
    head, separator, payload = text.partition('="')
    if not separator or head.strip() != "v_" + exchange.lower() + digits:
        return None
    fields = payload.split('"', 1)[0].split("~")
    if len(fields) <= 30 or fields[2] != digits or not re.fullmatch(r"\d{14}", fields[30]):
        return None
    stamp = datetime.strptime(fields[30], "%Y%m%d%H%M%S").replace(tzinfo=checked.tzinfo)
    volume, buy, sell = (number(fields[i]) for i in (6, 7, 8))
    if stamp.weekday() >= 5 or stamp > checked + timedelta(seconds=15) or stamp.hour < 9:
        return None
    if not volume or buy is None or sell is None or not (0 <= buy <= volume and 0 <= sell <= volume):
        return None
    if not 0 < buy + sell <= volume:
        return None
    row = {"t": stamp.isoformat(sep=" ", timespec="seconds")[:19], "buy": round(buy * 100),
           "sell": round(sell * 100), "other": round((volume - buy - sell) * 100),
           **dict.fromkeys(("buyAmount", "sellAmount", "otherAmount"))}
    return {"date": stamp.date().isoformat(), "asOf": stamp.strftime("%H:%M:%S"), "snapshot": True,
            "source": source, "mode": "online", "fetched": checked.isoformat(timespec="seconds"), "rows": [row]}


def totals(rows):
    return {**{key: sum(row[key] for row in rows) for key in FIELDS},
            "net": sum(row["buy"] - row["sell"] for row in rows),
            "netAmount": sum(row["buyAmount"] - row["sellAmount"] for row in rows)}


def through(snapshot, cutoff):
    return [row for row in snapshot["rows"] if row["t"][11:] <= cutoff]


def summarize(current, previous, previous_date):
    data = {key: current[key] for key in ("date", "asOf", "fetched", "source", "mode")}
    if current.get("snapshot"):
        row = current["rows"][0]
        return {**data, "snapshot": True, "totals": {**{key: row[key] for key in FIELDS},
                "net": row["buy"] - row["sell"], "netAmount": None},
                "previousDate": previous_date, "bars": [], "comparison": None}
    data.update({"totals": totals(current["rows"]), "previousDate": previous_date,
                 "bars": [{"time": row["t"][11:], **{k: row[k] for k in ("buy", "sell", "other")}}
                          for row in through(current, current["through"])], "comparison": None})
    if not previous or previous["date"] != previous_date or previous["source"] != current["source"]:
        return data
    cutoff = min(current["through"], previous["through"])
    current_rows, previous_rows = through(current, cutoff), through(previous, cutoff)
    if not current_rows or not previous_rows:
        return data
    today, earlier = totals(current_rows), totals(previous_rows)
    if today["buy"] + today["sell"] == 0 or earlier["buy"] + earlier["sell"] == 0:
        return data
    data["comparison"] = {"through": cutoff, "changes": {key: comparison(today[key], earlier[key])
                          for key in ("buy", "sell", "other", "net")}}
    return data
