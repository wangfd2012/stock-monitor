"""Windows companion for the local TDX terminal; listens only on IPv4 loopback."""
import argparse
import json
import logging
import logging.handlers
import os
import sys
import threading
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request

import ai_review
import analytics
import position_research
import buy_signal
import market
import overnight
import overseas_risk
import ownership
import tradeflow
import value_watch
import ivp_research
import intraday_strategies
import technical_review

APP_ID = "market-desk-local"
DEFAULT_PORT = 18765
STATIC = Path(__file__).resolve().parent / "web"
PUBLIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/mark.svg": ("mark.svg", "image/svg+xml"),
}
log = logging.getLogger(APP_ID)


def provenance(group):
    if not group:
        return None
    return {"source": group["source"], "mode": group["mode"],
            "latest": group["rows"][-1]["t"], "fetched": group.get("fetched"),
            "count": len(group["rows"]), "adjusted": group["adjusted"],
            "turnoverBasis": group.get("turnoverBasis")}


def checked_at(group, default):
    stamp = group.get("fetched") if group else None
    return datetime.fromisoformat(stamp) if stamp else default


def minute_time(row, group, stamp):
    end = datetime.fromisoformat(row["t"]).replace(tzinfo=market.CN)
    return min(end, checked_at(group, stamp))


def native_live_feed(tq, quote, five, stamp):
    closed = buy_signal.closed_rows(five, stamp)
    latest = closed[-1]["t"] if closed else None
    feed = {"state": "closed", "minuteAt": latest, "quoteAt": None}
    if not market.market_open(stamp):
        return feed
    if not tq:
        return {**feed, "state": "disconnected"}
    if not quote or not quote.get("snapshot"):
        return {**feed, "state": "waiting-quote"}
    expected = buy_signal.slot_label(buy_signal.cutoff(stamp))
    date = stamp.date().isoformat()
    live_minute = (five and five["source"] == market.TDX and five["mode"] == "online"
                   and expected and latest and latest >= date + " " + expected)
    return {**feed, "state": "live" if live_minute else "quote-only", "quoteAt": quote["t"],
            "expected": date + " " + expected if expected else None}


def build_dashboard(code, period, block, source_mode="tdx", view="analysis"):
    detail = view == "analysis"
    direction_eligible = overnight.is_stock(code)
    benchmarks = ([(kind, item[0]) for kind, item in buy_signal.BENCHMARKS.items()]
                  if direction_eligible and view != "overnight" else ())
    market_reference = intraday_strategies.reference(code) if direction_eligible and view != "overnight" else None
    if market_reference:
        benchmarks.append(("broad", market_reference[0]))
    sector, peer_codes = value_watch.sector_peers(code) if direction_eligible and view != "overnight" else ("", ())
    benchmarks.extend((f"sector-{peer}", peer) for peer in peer_codes)
    day, five, selected, margin, turnover, tq, tape, refs, disclosures = market.get_data(
        code, period, with_direction=direction_eligible, benchmarks=benchmarks, source_mode=source_mode,
        detail=detail,
    )
    stamp = market.now_cn()
    minute = selected if period == "1m" else None
    daily = day["rows"] if day else []
    five_rows = five["rows"] if five else []
    groups = analytics.daily_sessions(five_rows)
    precision = (turnover or day or five or selected or {}).get("decimal", 2)
    five_checked = checked_at(five, stamp)
    flow = analytics.aligned_flow(groups, five_checked)
    main_source = day if period == "day" else selected if period in ("1m", "week", "month") else five
    main = main_source["rows"] if main_source else []
    chart_checked = checked_at(main_source, stamp)
    if period in ("15m", "30m", "60m"):
        main = analytics.combine_minutes(main, int(period[:-1]), chart_checked)
    rows = analytics.indicators(main, chart_checked, period)
    quote = None
    last = daily[-1] if daily else None
    intraday_source = max((item for item in (minute, five) if item),
                          key=lambda item: minute_time(item["rows"][-1], item, stamp), default=None)
    intraday = intraday_source["rows"][-1] if intraday_source else None
    intraday_date = intraday["t"][:10] if intraday else None
    daily_partial = last and analytics.incomplete(last, checked_at(day, stamp), "day")
    if intraday and (last is None or intraday_date > last["t"] or (intraday_date == last["t"] and daily_partial)):
        date = intraday_date
        today = last if last and last["t"] == date else None
        prior = next((r for r in reversed(daily) if r["t"] < date), None)
        # Daily report gives the provider's comparable change, including ex-dividend days.
        basis = today["c"]/(1+today["pct"]/100) if today and today["pct"] is not None and today["pct"] > -100 else None
        raw_change = bool(not basis and prior and day["mode"] == "local")
        if not basis and prior and (day["adjusted"] or raw_change):
            basis = prior["c"]
        pct = (intraday["c"]/basis-1)*100 if basis else None
        quote = {"c": intraday["c"], "t": intraday["t"], "move": pct,
                 "rawChange": raw_change,
                 "a": today["a"] if today and today["a"] is not None else
                 (flow["amount"] if flow and flow["date"] == date else None),
                 "decimal": precision, "source": intraday_source["source"], "mode": intraday_source["mode"],
                 "checked": checked_at(intraday_source, stamp).isoformat(timespec="seconds"),
                 "partial": analytics.incomplete(intraday, checked_at(intraday_source, stamp), "5m")}
    elif last:
        pct = last["pct"]
        raw_change = pct is None and len(daily) > 1 and day["mode"] == "local"
        if pct is None and len(daily) > 1 and (day["adjusted"] or raw_change):
            pct = (last["c"]/daily[-2]["c"]-1)*100
        quote = {"c": last["c"], "t": last["t"], "move": pct, "rawChange": raw_change,
                 "a": last["a"], "decimal": precision, "source": day["source"], "mode": day["mode"],
                 "checked": checked_at(day, stamp).isoformat(timespec="seconds"),
                 "partial": daily_partial}
    market_is_open = market.market_open(stamp)
    if quote:
        age = (stamp-minute_time(intraday, intraday_source, stamp)).total_seconds() if len(quote["t"]) > 10 else None
        quote["lag"] = bool(market_is_open and
                            (quote["t"][:10] != stamp.date().isoformat() or (age is not None and age > 12*60)))
    live_feed = None
    if source_mode == "tdx":
        if market_is_open:
            current = market.safe_call(market.tq_snapshot, code, stamp, (five, minute, day)) if tq else None
            if current:
                quote = {**current, "decimal": precision, "a": (quote or {}).get("a")
                         if (quote or {}).get("t", "")[:10] == current["t"][:10] else None}
            elif quote:
                quote["lag"] = True
        live_feed = native_live_feed(tq, quote, five, stamp)

    daily_feeds = [(group["rows"], checked_at(group, stamp)) for group in (turnover, day) if group]
    funds = analytics.session_comparison(quote["t"][:10], flow, daily_feeds) if quote else None
    scenario_day = next((group for group in (day, turnover) if group and group["adjusted"]), None)
    default_name = market.terminal_name(code) or ("上证指数" if code == "999999.SH" else code)
    name = next((g["name"] for g in (day, turnover, five, selected, margin) if g and g.get("name")), default_name)
    common = {
        "code": code, "name": name, "period": period, "block": block, "decimal": precision, "quote": quote,
        "isIndex": market.is_index(code), "sourceMode": source_mode,
        "now": stamp.isoformat(timespec="seconds"), "marketOpen": market_is_open,
        "bars": rows[-360:] if detail or view == "technical" else rows[-1:], "flow": flow, "funds": funds,
        "sources": {"chart": provenance(main_source), "minute": provenance(five or minute), "tq": tq},
        "liveFeed": live_feed,
    }
    if view in ("analysis", "decision"):
        ready = live_feed["state"] == "live" if live_feed else bool(quote and not quote.get("lag"))
        common["domesticTape"] = overseas_risk.domestic_tape(
            five, refs.get("broad"), market_reference[1] if market_reference else None, stamp, market_is_open, ready,
        )
        cutoff = stamp.date().isoformat()
        after_close = (stamp.hour, stamp.minute) >= (15, 0)
        known = set(groups).union(row["t"] for row in daily)
        for row in (refs.get("broad") or {}).get("rows", ()):
            known.add(row["t"][:10])
        expected = max((date for date in known if date < cutoff or (date == cutoff and after_close)), default=None)
        research_day = scenario_day if scenario_day and (not last or scenario_day["rows"][-1]["t"] >= last["t"]) else day
        common["positionResearch"] = position_research.report(
            research_day, stamp, checked_at(research_day, stamp), expected, code, market, detail,
        )
    if view != "overnight":
        common["buySignal"] = buy_signal.report(
            direction_eligible, five, refs, scenario_day, stamp, market_is_open, period=period,
            chart_rows=rows, chart_checked=chart_checked, sessions=(row["t"] for row in daily),
            include_history=detail,
        )
        peers = [refs.get(f"sector-{peer}") for peer in peer_codes]
        common["intradayStrategies"] = intraday_strategies.report(
            direction_eligible, five, refs.get("broad"), market_reference[1] if market_reference else None,
            sector, peers, (row["t"] for row in daily), stamp, market_is_open,
        )
        if market_is_open and live_feed and live_feed["state"] != "live":
            for key in ("buySignal", "intradayStrategies"):
                common[key]["live"] = False
    if view in ("decision", "technical"):
        return common

    quote_date = quote["t"][:10] if quote else None
    session = groups.get(quote_date)
    first_five = session[0] if session and session[0]["t"] == quote_date + " 09:35" and session[0]["v"] > 0 else None
    next_session = overnight.scenarios(code, scenario_day["rows"] if scenario_day else [],
                                       checked_at(scenario_day, stamp), quote, first_five)
    if scenario_day:
        next_session["source"] = provenance(scenario_day)
    common["overnight"] = next_session
    if not detail:
        return common

    closed_groups = analytics.daily_sessions(buy_signal.closed_rows(five, stamp))
    target, target_slot = buy_signal.signal_window(stamp, market_is_open, set(closed_groups).union(row["t"] for row in daily))
    profiles = [
        analytics.tpo_details(session, block, precision, stamp,
                              buy_signal.slot_label(target_slot) if date == target else "15:00")
        for date, session in list(closed_groups.items())[-7:]
    ]
    profiles = [item for item in profiles if item]
    direction = {"eligible": direction_eligible}
    if quote and direction_eligible and source_mode == "mixed":
        quote_date = quote["t"][:10]
        if not tape or tape["date"] != quote_date:
            archived = market.archived_direction(code, quote_date)
            tape = {**archived, "mode": "cache"} if archived else None
        if tape:
            previous_date = funds["previousDate"] if funds else None
            direction.update(tradeflow.summarize(tape, market.archived_direction(code, previous_date), previous_date))
    finance = analytics.margin_summary(
        margin["rows"], turnover["rows"] if turnover else daily, groups, five_checked,
    ) if margin else None
    cost_rows = turnover["rows"] if turnover else []
    if cost_rows and quote:
        cost_rows = [r for r in cost_rows if r["t"] <= quote["t"][:10]]
    chips = analytics.cost_profile(cost_rows, quote["c"] if quote else None)

    previous_date = funds["previousDate"] if funds else None
    reference = next((p for p in profiles if p["complete"] and p["date"] == previous_date), None)
    common["sources"].update(finance=provenance(margin), chips=provenance(turnover))
    return {
        **common, "profiles": list(reversed(profiles)),
        "direction": direction, "finance": finance, "chips": chips,
        "ownership": ownership.report(direction_eligible, disclosures, stamp.date()),
        "observations": analytics.observations(rows, flow, reference, finance, chips, quote, period),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = APP_ID

    def send(self, status, mime, payload):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; "
                         "connect-src 'self'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'; form-action 'self'")
        self.end_headers()
        self.wfile.write(payload)

    def json(self, data, status=200):
        self.send(status, "application/json; charset=utf-8",
                  json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode())

    def local_request(self, write=False):
        port = self.server.server_port
        host = self.headers.get("Host")
        origin = self.headers.get("Origin")
        return host in (f"127.0.0.1:{port}", f"localhost:{port}") and (
            origin == f"http://{host}" if write or origin else True)

    def do_GET(self):
        if not self.local_request():
            self.json({"error": "此服务仅在本机使用"}, 403)
            return
        target = urlsplit(self.path)
        try:
            if target.path in PUBLIC_FILES:
                name, mime = PUBLIC_FILES[target.path]
                self.send(200, mime, (STATIC / name).read_bytes())
            elif target.path == "/api/health":
                self.json({"app": APP_ID})
            elif target.path == "/api/watchlist":
                self.json(market.watchlists())
            elif target.path == "/api/value-watch":
                source_mode = parse_qs(target.query).get("source", ["tdx"])[0]
                if source_mode not in market.SOURCE_MODES:
                    raise ValueError("请选择有效的行情来源。")
                self.json(value_watch.report(source_mode))
            elif target.path == "/api/overseas-risk":
                public = parse_qs(target.query).get("public", ["0"])[0]
                if public not in ("0", "1"):
                    raise ValueError("请选择有效的外盘行情来源。")
                self.json(overseas_risk.report(market.now_cn(), public == "1"))
            elif target.path == "/api/research":
                code = market.symbol(parse_qs(target.query).get("code", ["600000.SH"])[0])
                self.json(ivp_research.context(code, value_watch.valuation_for(code)))
            elif target.path == "/api/ai/status":
                self.json(ai_review.status())
            elif target.path == "/api/analysis":
                query = parse_qs(target.query)
                code = market.symbol(query.get("code", ["600000.SH"])[0])
                period = query.get("period", ["day"])[0]
                block = int(query.get("block", ["30"])[0])
                source_mode = query.get("source", ["tdx"])[0]
                if period not in analytics.PERIODS or block not in (15, 30, 60):
                    self.json({"error": "请选择有效的 K 线周期和 TPO 时段。"}, 400)
                    return
                if source_mode not in market.SOURCE_MODES:
                    self.json({"error": "请选择有效的行情来源。"}, 400)
                    return
                view = query.get("view", ["analysis"])[0]
                if view not in ("decision", "analysis", "overnight"):
                    raise ValueError("请选择有效的观察页面。")
                self.json(build_dashboard(code, period, block, source_mode, view))
            else:
                self.json({"error": "页面不存在"}, 404)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except ValueError as error:
            self.json({"error": str(error)}, 400)
        except Exception:
            log.exception("异常请求 %s", target.path)
            self.json({"error": "数据处理暂时失败，请刷新重试。"}, 500)

    def read_post(self, limit, label):
        message = f"{label}请求格式无效。"
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if (not 0 < size <= limit or self.headers.get("Transfer-Encoding") or
                    self.headers.get_content_type() != "application/json"):
                raise ValueError
            data = json.loads(self.rfile.read(size))
        except (ValueError, UnicodeError):
            raise ValueError(message) from None
        if not isinstance(data, dict):
            raise ValueError(message)
        return data

    def request_review(self, payload):
        code = market.symbol(payload.get("code"))
        period = payload.get("period", "day")
        block = payload.get("block", 30)
        source_mode = payload.get("source", "tdx")
        if (not isinstance(period, str) or period not in analytics.PERIODS or
                type(block) is not int or block not in (15, 30, 60) or source_mode not in market.SOURCE_MODES):
            raise ValueError("请选择有效的行情来源和周期。")
        mode = payload.get("mode", "technical")
        if mode not in ("technical", "ivp"):
            raise ValueError("请选择有效的研判类型。")
        fields = ["policy", "news"]
        if mode == "ivp":
            fields.append("industry")
            if payload.get("includeContact") is True:
                fields.append("contact")
        notes = {}
        for field in fields:
            value = payload.get(field, "")
            if not isinstance(value, str) or len(value) > 1200:
                raise ValueError("每项补充资料最多 1200 字。")
            if value.strip():
                notes[field] = value.strip()
        config = ai_review.load_config()
        if not ai_review.MODEL_GUARD.acquire(blocking=False):
            raise ai_review.AIError("已有一份研判正在生成，请稍后再试。", 429)
        try:
            if mode == "ivp":
                research = ivp_research.context(code, value_watch.valuation_for(code))
                data = build_dashboard(code, period, block, source_mode, "decision")
                return ai_review.review_ivp(config, data, research, notes)
            data = build_dashboard(code, period, block, source_mode, "technical")
            if payload.get("publicOverseas") is True:
                overseas = overseas_risk.report(market.now_cn(), True)
                data["overseasRisk"] = {key: overseas[key] for key in
                                        ("target", "state", "label", "note", "metrics", "marker")}
            feeds = market.get_review_feeds(code, source_mode, technical_review.STYLE_REFERENCES)
            return ai_review.review(config, data, notes, technical_review.context(feeds, data))
        finally:
            ai_review.MODEL_GUARD.release()

    def do_POST(self):
        path = urlsplit(self.path).path
        if path not in ("/api/watchlist", "/api/ai"):
            self.json({"error": "页面不存在"}, 404)
            return
        if not self.local_request(write=True):
            self.json({"error": "此操作仅在本机观察台使用。"}, 403)
            return
        try:
            if path == "/api/ai":
                self.json(self.request_review(self.read_post(16384, "AI 研判")))
            else:
                data = self.read_post(1024, "自选")
                self.json(market.change_watchlist(data.get("action"), data.get("code")))
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except ai_review.AIError as error:
            self.json({"error": str(error)}, error.status)
        except ValueError as error:
            self.json({"error": str(error)}, 400)
        except Exception as error:
            if path == "/api/ai":
                log.error("AI 研判处理失败 (%s)", type(error).__name__)
                self.json({"error": "AI 研判处理失败，请稍后重试。"}, 500)
            else:
                log.exception("保存观察台自选失败")
                self.json({"error": "无法保存本机自选，请稍后重试。"}, 500)

    def log_message(self, fmt, *args):
        if args and str(args[1]) not in ("200", "304", "404"):
            log.info(fmt, *args)


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def server_bind(self):
        if os.name == "nt":
            import socket
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def already_running(url):
    try:
        with market.NO_PROXY.open(Request(url + "/api/health"), timeout=1) as response:
            return json.load(response).get("app") == APP_ID
    except (OSError, ValueError, AttributeError):
        return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--open", action="store_true", help="open the companion in the default browser")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args()
    market.CACHE_ROOT.mkdir(parents=True, exist_ok=True)
    log_handler = logging.handlers.RotatingFileHandler(market.CACHE_ROOT / "server.log", maxBytes=256000,
                                                       backupCount=1, encoding="utf-8")
    logging.basicConfig(handlers=[log_handler], level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    url = f"http://127.0.0.1:{args.port}"
    if already_running(url):
        if args.open:
            webbrowser.open(url)
        return
    try:
        server = LocalServer(("127.0.0.1", args.port), Handler)
    except OSError:
        log.exception("无法监听 %s", url)
        if args.open and sys.platform == "win32":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, f"无法启动本地服务。请检查端口 {args.port} 是否被占用。",
                                              "量价看盘助手", 0x10)
        raise
    log.info("Listening on %s", url)
    if args.open:
        threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
    with server:
        server.serve_forever(poll_interval=.5)


if __name__ == "__main__":
    main()
