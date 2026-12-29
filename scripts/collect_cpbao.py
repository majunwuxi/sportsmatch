"""Collect one sales-day round and report data quality separately from process health."""
import json
import logging
import os
from datetime import datetime
from http.client import HTTPException

from app import conn, notify, safe_exception_detail
from odds_board import MARKETS, SCHEMA, TZ, collect

RUN_SCHEMA = """CREATE TABLE IF NOT EXISTS cpbao_runs (
    finished TEXT PRIMARY KEY, sale_day TEXT NOT NULL, status TEXT NOT NULL,
    details TEXT NOT NULL, partial_streak INTEGER NOT NULL, alerted INTEGER NOT NULL)"""
ALERT_AFTER = 3


def alert(message):
    logging.error("ODDS_ALERT %s", message)
    if not (os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID")):
        logging.error("Telegram 未配置，告警仅写入日志")
        return False
    try:
        notify(message)
        return True
    except Exception as exc:
        logging.error("盘口告警发送失败 %s", safe_exception_detail(exc))
        return False


def read_market(market, day, pages):
    warnings = []
    error = ""
    try:
        games = collect(market, day, pages=pages, warnings=warnings)
    except (OSError, HTTPException, ValueError, LookupError) as exc:
        error = safe_exception_detail(exc)
        games = []

    # A line on its own is not an offered price.
    first_price = 4 if market in ("RQSPF", "RFSF", "DXF") else 3
    usable = sum(any(v is not None for v in game[first_price:]) for game in games)
    complete = sum(None not in game[3:] for game in games)
    if not error and not usable and (games or warnings):
        error = "没有有效赔率"
    if error:
        state = "FAILED"
        logging.warning("%s %s 采集失败 %s", day, market, error)
    elif not games:
        state = "NO_GAMES"
    elif warnings or complete < len(games):
        state = "PARTIAL_SUCCESS"
    else:
        state = "SUCCESS"
    detail = dict(status=state, observed=datetime.now(TZ).isoformat(), rows=len(games),
                  usable=usable, complete=complete, warnings=warnings, error=error)
    return games, detail


def run():
    day = datetime.now(TZ).date().isoformat()
    pages, details, snapshots = {}, {}, []
    for market in MARKETS:
        games, detail = read_market(market, day, pages)
        details[market] = detail
        snapshots.append((day, market, detail["observed"], json.dumps(games, ensure_ascii=False),
                          detail["error"]))

    states = {d["status"] for d in details.values()}
    if states == {"FAILED"}:
        status = "FAILED"
    elif states <= {"SUCCESS", "NO_GAMES"}:
        status = "SUCCESS"
    else:
        status = "PARTIAL_SUCCESS"

    finished = datetime.now(TZ).isoformat()
    streak, alerted = 0, 0
    with conn() as db:
        db.execute(SCHEMA)
        db.execute(RUN_SCHEMA)
        if status == "PARTIAL_SUCCESS":
            last = db.execute("SELECT partial_streak,alerted FROM cpbao_runs ORDER BY finished DESC LIMIT 1").fetchone()
            streak = 1 + (last["partial_streak"] if last else 0)
            alerted = last["alerted"] if last else 0
        db.executemany("INSERT INTO cpbao_snapshots (sale_day,market,observed,payload,error) VALUES (?,?,?,?,?)",
                       snapshots)
        db.execute("INSERT INTO cpbao_runs (finished,sale_day,status,details,partial_streak,alerted) VALUES (?,?,?,?,?,?)",
                   (finished, day, status, json.dumps(details, ensure_ascii=False), streak, alerted))

    summary = ", ".join(f"{m}={d['status']}({d['complete']}/{d['rows']})" for m, d in details.items())
    message = f"SportsMatch 盘口 {finished} {status} 连续部分成功={streak} {summary}"
    if status == "FAILED":
        alert(message)
        return 1
    if streak >= ALERT_AFTER and not alerted and alert(message):
        with conn() as db:
            db.execute("UPDATE cpbao_runs SET alerted=1 WHERE finished=?", (finished,))
    print(message, flush=True)
    return 0


def main():
    try:
        return run()
    except Exception as exc:
        alert(f"SportsMatch 盘口 FAILED {datetime.now(TZ).isoformat()} {type(exc).__name__}，请检查采集日志")
        logging.error("FAILED %s", safe_exception_detail(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
