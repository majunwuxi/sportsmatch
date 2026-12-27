import json
from datetime import datetime

from app import conn
from odds_board import MARKETS, SCHEMA, TZ, collect


def main():
    day = datetime.now(TZ).date().isoformat()
    failed = False
    with conn() as db:
        db.execute(SCHEMA)
    pages = {}  # Share the SPF response within this run only.
    for market in MARKETS:
        try:
            games = collect(market, day, pages=pages)
            error = ""
        except (OSError, ValueError, LookupError) as exc:
            error = str(exc)
            games = []
            failed = True
        observed = datetime.now(TZ).isoformat()
        with conn() as db:
            db.execute("INSERT INTO cpbao_snapshots (sale_day,market,observed,payload,error) VALUES (?,?,?,?,?)",
                       (day, market, observed, json.dumps(games, ensure_ascii=False), error))
        print(market, observed, error or f"{len(games)} 场", flush=True)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
