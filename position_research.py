"""Medium-term evidence built from completed closing prices."""
from datetime import datetime
from functools import lru_cache
import json
import logging
from math import isclose
from tempfile import NamedTemporaryFile
from threading import Lock, Thread

import analytics

HORIZONS = (("3 个月", 63), ("6 个月", 126), ("12 个月", 252))
WAVE_WINDOWS = {"day": (0.08, 126), "week": (0.12, 65)}
EXCHANGES = {0: "SZ", 1: "SH", 2: "BJ"}
log = logging.getLogger(__name__)
_action_guard = Lock()
_action_state = (None, "missing", None)


def fingerprint(path):
    info = path.stat()
    return info.st_size, info.st_mtime_ns


def rebuild_actions(source, cache, key):
    """Index category-one events locally and write only a complete matching snapshot."""
    from pytdx.reader.gbbq_reader import GbbqReader

    table = GbbqReader().get_df(str(source))
    events = {}
    for market_id, code, day, _, cash, rights_price, bonus, rights in table.loc[table.category == 1].itertuples(index=False, name=None):
        exchange = EXCHANGES.get(market_id)
        if exchange and 19000101 <= day <= 20991231:
            day = str(day)
            event = [f"{day[:4]}-{day[4:6]}-{day[6:]}", cash, rights_price, bonus, rights]
            batch = events.setdefault(f"{code}.{exchange}", [])
            if event not in batch:
                batch.append(event)
    for batch in events.values():
        batch.sort()
    if fingerprint(source) != key:
        raise ValueError("除权资料读取期间发生更新")
    cache.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=cache.parent, suffix=".tmp", delete=False) as stream:
        temp = cache.parent / stream.name
        try:
            json.dump({"key": key, "events": events}, stream, separators=(",", ":"), allow_nan=False)
        except (OSError, ValueError):
            stream.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        if fingerprint(source) != key:
            raise ValueError("除权资料在写入前发生更新")
        temp.replace(cache)
    finally:
        temp.unlink(missing_ok=True)
    return events


@lru_cache(maxsize=2)
def cached_actions(cache, key):
    try:
        payload = json.loads(cache.read_text(encoding="utf-8"))
        if tuple(payload["key"]) == key and isinstance(payload["events"], dict):
            return payload["events"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def load_actions(source, cache, key):
    global _action_state
    try:
        events = rebuild_actions(source, cache, key)
        status = "ready"
    except Exception:
        log.exception("读取通达信本地除权资料失败")
        events, status = None, "missing"
    with _action_guard:
        if _action_state[0] == key:
            _action_state = key, status, events


def native_actions(root, cache_dir, code, zone):
    global _action_state
    source = root / "T0002" / "hq_cache" / "gbbq"
    cache = cache_dir / "position-corporate-actions-v1.json"
    try:
        key = fingerprint(source)
    except OSError:
        return "missing", None, None
    date = datetime.fromtimestamp(key[1] / 1_000_000_000, zone).date().isoformat()
    with _action_guard:
        if _action_state[0] != key:
            existing = cached_actions(cache, key)
            if existing is not None:
                _action_state = key, "ready", existing
            else:
                _action_state = key, "loading", None
                Thread(target=load_actions, args=(source, cache, key), daemon=True).start()
        _, status, events = _action_state
    return status, date, events.get(code, ()) if events is not None else None


def adjusted_closes(rows, actions):
    """Adjust historical closes by ex-date reference ratios, anchoring to the last close."""
    if not rows:
        return []
    intervals = {}
    event_iter = iter(event for event in actions if rows[0]["t"] < event[0] <= rows[-1]["t"])
    event = next(event_iter, None)
    for prior, current in zip(rows, rows[1:]):
        theoretical = prior["c"]
        while event and event[0] <= current["t"]:
            _, cash, rights_price, bonus, rights = event
            if min(cash, rights_price, bonus, rights) < 0:
                raise ValueError("无效除权资料")
            theoretical = (10 * theoretical - cash + rights * rights_price) / (10 + bonus + rights)
            if theoretical <= 0:
                raise ValueError("无效除权参考价")
            event = next(event_iter, None)
        if theoretical != prior["c"]:
            intervals[prior["t"]] = theoretical / prior["c"]
    factor = 1.0
    result = []
    for row in reversed(rows):
        factor *= intervals.get(row["t"], 1.0)
        result.append({"date": row["t"], "price": row["c"] * factor})
    return list(reversed(result))


def confirmed_wave(points, limit, span, detail):
    """A pivot's trade date and the later date it became knowable are distinct."""
    turns = []
    direction = None
    high = low = points[0]
    for point in points[1:]:
        price = point["price"]
        up = low["price"] * (1 + limit)
        down = high["price"] * (1 - limit)
        if direction != "up" and (price > up or isclose(price, up, rel_tol=1e-12)):
            turns.append({**low, "kind": "low", "confirmedOn": point["date"]})
            direction, high = "up", point
        elif direction != "down" and (price < down or isclose(price, down, rel_tol=1e-12)):
            turns.append({**high, "kind": "high", "confirmedOn": point["date"]})
            direction, low = "down", point
        elif direction == "up":
            if price >= high["price"]:
                high = point
        elif direction == "down":
            if price <= low["price"]:
                low = point
        else:
            if price >= high["price"]:
                high = point
            if price <= low["price"]:
                low = point

    highs = [item["price"] for item in turns if item["kind"] == "high"]
    lows = [item["price"] for item in turns if item["kind"] == "low"]
    structure = "limited"
    if min(len(highs), len(lows)) >= 2:
        structure = ("rising" if highs[-1] > highs[-2] and lows[-1] > lows[-2] else
                     "falling" if highs[-1] < highs[-2] and lows[-1] < lows[-2] else "mixed")
    extreme = high if direction == "up" else low if direction == "down" else None
    trigger = extreme["price"] * (1 - limit if direction == "up" else 1 + limit) if extreme else None
    out = {"threshold": limit * 100, "asOf": points[-1]["date"], "direction": direction,
           "structure": structure, "latestTurn": turns[-1] if turns else None,
           "extreme": extreme, "trigger": trigger, "bars": len(points)}
    if detail:
        out.update(series=points[-span:], turns=turns[-12:])
    return out


def report(day, stamp, fetched, expected, code, market, detail=False):
    pending = {"state": "pending", "action": "等待日线数据",
               "reason": "需要已收盘日线才能核对中长期趋势。", "horizons": [], "waves": {}}
    if not day:
        return pending
    effective = min(stamp, fetched)
    rows = [row for row in day["rows"] if not analytics.incomplete(row, effective, "day") and row["v"] > 0]
    if not rows:
        return pending

    basis = "行情源前复权"
    last = rows[-1]["t"]
    pending.update(asOf=last, expected=expected, source=day["source"])
    index = market.is_index(code)
    if index:
        basis = "指数收盘点位"
        actions = ()
    elif day["adjusted"]:
        actions = ()
    else:
        status, actions_date, actions = native_actions(market.TDX_ROOT, market.CACHE_ROOT, code, stamp.tzinfo)
        basis = "通达信本地除权调整"
        pending.update(actionsAsOf=actions_date)
        if status != "ready":
            reason = "正在读取通达信本地除权资料。" if status == "loading" else "缺少可读的本地除权资料，更新后再核对趋势。"
            return {**pending, "action": "等待除权资料", "reason": reason}
        if actions_date < last:
            return {**pending, "action": "等待除权资料更新",
                    "reason": f"除权资料截至 {actions_date}，最新已收日线是 {last}。"}
    try:
        daily = adjusted_closes(rows, actions)
    except ValueError:
        log.warning("无法核对 %s 的除权参考价", code)
        return {**pending, "action": "复核除权资料", "reason": "发现异常除权记录，等待核对后计算趋势。"}

    weeks = {}
    for row in daily:
        end = analytics.bar_end(row["date"], "week")
        if end <= effective.replace(tzinfo=None) and (not expected or last >= expected or end.date().isoformat() < expected):
            weeks[end.date()] = row
    # A holiday-shortened week is available when its scheduled Friday has passed.
    if daily and effective.date() < stamp.date() and last == expected:
        end = analytics.bar_end(last, "week")
        if end <= stamp.replace(tzinfo=None):
            weeks[end.date()] = daily[-1]
    weekly = list(weeks.values())
    waves = {period: confirmed_wave(points, *WAVE_WINDOWS[period], detail)
             for period, points in (("day", daily), ("week", weekly)) if len(points) >= 2}
    horizons = [{"label": label, "sessions": span,
                 "return": (daily[-1]["price"] / daily[-span-1]["price"] - 1) * 100 if len(daily) > span else None}
                for label, span in HORIZONS]
    short, middle, long = (item["return"] for item in horizons)
    week = waves.get("week", {})
    direction = week.get("direction")
    structure = week.get("structure")
    stale = expected and last < expected
    if stale:
        state, action = "pending", "等待最新日线"
        reason = f"日线收至 {last}，已知交易数据到 {expected}。补齐收盘后复核。"
    elif any(value is None for value in (short, middle, long)) or not direction:
        state, action = "pending", "等待趋势证据"
        reason = "需要 3、6、12 个月可比收盘，并等到首个周线转折确认。"
    elif middle < 0 and (long < 0 or (direction == "down" and structure == "falling")):
        state, action = "weak", "先复核持有理由"
        reason = "6 个月趋势偏弱，且 12 个月为负或周线高低点随下行浪下移。"
    elif min(short, middle, long) > 0 and direction == "up" and structure != "falling":
        state, action = "review", "可进入估值复核"
        reason = "3、6、12 个月收盘涨幅均为正，周线处于上行段。结合 IVP 核对估值与盈利假设。"
    else:
        state, action = "observe", "继续观察，等周线确认"
        reason = "月度收益与周线浪型尚未形成完整的同向证据。"
    return {**pending, "state": state, "action": action, "reason": reason, "basis": basis,
            "unit": "点" if index else "元", "horizons": horizons, "waves": waves}
