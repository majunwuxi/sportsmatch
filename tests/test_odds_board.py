import json
from datetime import datetime
from email.message import Message
from io import BytesIO
from urllib.parse import parse_qs, urlsplit

import pytest

import odds_board

from odds_board import parse


DAY = "2026-12-27"


def page(*cells, day=DAY):
    columns = ["周日 001", "联赛", "20:00", "甲 vs 乙", *cells, "", "9.1 9.2 9.3", "析"]
    match = "".join(f"<td>{value}</td>" for value in columns)
    return f"<table><tr><td>{day} 周日 共 1 场</td></tr><tr>{match}</tr></table>"


@pytest.mark.parametrize("line", ["-1", "+2"])
def test_soccer_separates_both_lines_and_excludes_european_prices(line):
    html = page(f"<span>0</span><span>1.67 3.30 4.20</span><span>{line} 3.22 3.40 1.87</span>")
    assert parse(html, "SPF", DAY)[0][3:] == ["1.67", "3.30", "4.20"]
    assert parse(html, "RQSPF", DAY)[0][3:] == [line, "3.22", "3.40", "1.87"]


def test_soccer_missing_quotes_do_not_shift_outcomes():
    assert parse(page("0 1.50 3.30 4.10"), "RQSPF", DAY)[0][3:] == [None] * 4
    assert parse(page("0 未开售 +1 2.30 - 2.90"), "RQSPF", DAY)[0][3:] == ["+1", "2.30", None, "2.90"]
    assert parse(page("0 -1 2.30 2.90"), "RQSPF", DAY)[0][3:] == ["-1", None, None, None]


def test_withdrawn_spf_is_isolated(caplog):
    only_line = page("-1 4.17 3.80 1.57")
    normal = page("0 2.01 3.30 2.95").replace("001", "002")
    html = only_line.replace("共 1", "共 2").replace("</table>", normal[normal.index("<tr><td>周"):])
    rows = parse(html, "SPF", DAY)
    assert rows[0][3:] == [None] * 3
    assert rows[1][3:] == ["2.01", "3.30", "2.95"]
    assert "SPF 周日001 缺少报价" in caplog.text
    assert parse(only_line, "RQSPF", DAY)[0][3:] == ["-1", "4.17", "3.80", "1.57"]
    assert parse(page("0 1.25 3.50 +1 4.17 3.80 1.57"), "SPF", DAY)[0][3:] == [None] * 3


def test_bad_and_duplicate_rows_do_not_drop_good_games():
    html = page("0 2.01 3.30 2.95").replace("共 1", "共 3")
    html = html.replace("</table>", "<tr><td>周日001</td></tr><tr><td>周日002</td></tr></table>")
    warnings = []
    assert parse(html, "SPF", DAY, warnings=warnings)[0][3:] == ["2.01", "3.30", "2.95"]
    assert len(warnings) == 3


def test_only_explicit_empty_sales_day_is_normal():
    header = f"<tr><td>{DAY} 周日 共 0 场</td></tr>"
    assert parse(header, "SPF", DAY) == []
    for html in ("", header.replace(DAY, "2026-12-26"), header.replace("共 0", "共 1")):
        with pytest.raises(ValueError):
            parse(html, "SPF", DAY)


def test_old_snapshot_and_null_display():
    import sqlite3
    with sqlite3.connect(":memory:") as db:
        db.row_factory = sqlite3.Row
        db.execute(odds_board.SCHEMA)
        payload = json.dumps([["周日001", "联赛", "甲 vs 乙", None, "—", "2.11"]])
        db.execute("INSERT INTO cpbao_snapshots VALUES (?,?,?,?,?)",
                   ("2020-01-01", "SPF", "2020-01-01T12:01:02+08:00", payload, ""))
        html = odds_board.board(db)
        assert "历史盘口，非实时数据" in html and "2020-01-01 12:01:02" in html
        assert "<td>—</td><td>—</td><td>2.11</td>" in html


@pytest.mark.parametrize("line", ["-4.5", "+1.5"])
def test_basketball_keeps_home_line_and_away_first_prices(line):
    assert parse(page("1.75", line, "1.65"), "RFSF", DAY)[0][3:] == [line, "1.75", "1.65"]


@pytest.mark.parametrize("line", ["", "未开售", "1.75", "NaN"])
def test_invalid_line_does_not_leave_detached_prices(line):
    assert parse(page("1.75", line, "1.65"), "RFSF", DAY)[0][3:] == [None] * 3


@pytest.mark.parametrize(("market", "values"), [
    ("SF", ["1.65", "2.11"]),
    ("DXF", ["214.5", "1.68", "1.72"]),
    ("JQS", ["11", "6", "4", "3", "4", "7", "9", "12"]),
])
def test_existing_prices(market, values):
    assert parse(page(*values), market, DAY)[0][3:] == values


def test_collect_and_display_handicap_history(tmp_path, monkeypatch):
    import app
    from scripts import collect_cpbao

    monkeypatch.setattr(app, "USE_POSTGRES", False)
    monkeypatch.setattr(app, "DB", tmp_path / "odds.sqlite3")
    requests = []
    line = "-4.5"

    def download(url, timeout):
        parts = urlsplit(url)
        query = parse_qs(parts.query)
        market = query["playType"][0]
        day = datetime.strptime(query["matchDate"][0], "%Y%m%d").date().isoformat()
        requests.append(market)
        if market == "RFSF":
            assert parts.path.startswith("/jclq/")
            if line is None:
                raise OSError("offline")
        samples = {
            "SPF": ["0 1.67 3.30 4.20 -1 3.22 3.40 1.87"],
            "JQS": ["11", "6", "4", "3", "4", "7", "9", "12"],
            "SF": ["1.65", "2.11"],
            "RFSF": ["1.75", line, "1.65"],
            "DXF": ["214.5", "1.68", "1.72"],
        }
        response = BytesIO(page(*samples[market], day=day).encode())
        response.headers = Message()
        return response

    monkeypatch.setattr(odds_board, "urlopen", download)
    assert collect_cpbao.main() == 0
    line = "-5.5"
    assert collect_cpbao.main() == 0
    line = None
    assert collect_cpbao.main() == 0
    assert requests.count("SPF") == 3
    assert len(requests) == 15
    with app.conn() as db:
        assert db.execute("SELECT COUNT(*) FROM cpbao_snapshots").fetchone()[0] == 18
        rows = db.execute("SELECT payload,error FROM cpbao_snapshots WHERE market='RFSF' ORDER BY observed").fetchall()
        assert [json.loads(r["payload"])[0][3] for r in rows[:2]] == ["-4.5", "-5.5"]
        assert rows[2]["error"] == "offline"
    html = app.latest_odds().body.decode()
    assert html.count("<table>") == 6
    assert "主队 vs 客队</th><th>主队让球数</th><th>让胜</th><th>让平</th><th>让负" in html
    assert "-1</td><td>3.22</td><td>3.40</td><td>1.87" in html
    assert "让分胜负</h2><p>本轮采集失败" in html
    assert "客队 vs 主队</th><th>主队让分值</th><th>让分客胜</th><th>让分主胜" in html
    assert "-5.5</td><td>1.75</td><td>1.65" in html
    assert "历史盘口，非实时数据" in html
    assert "-4.5" not in html


@pytest.fixture
def collector(tmp_path, monkeypatch):
    import app
    from scripts import collect_cpbao as c

    monkeypatch.setattr(app, "USE_POSTGRES", False)
    monkeypatch.setattr(app, "DB", tmp_path / "rounds.sqlite3")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-only")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "test-only")
    sent = []
    monkeypatch.setattr(c, "notify", sent.append)

    def download(market, day):
        if market == "SPF":
            return page("-1 4.17 3.80 1.57", day=day)
        return f"<tr><td>{day} 周日 共 0 场</td></tr>"

    monkeypatch.setattr(odds_board, "fetch_page", download)
    return c, sent


def last_run(c):
    with c.conn() as db:
        return db.execute("SELECT * FROM cpbao_runs ORDER BY finished DESC LIMIT 1").fetchone()


def test_partial_alert_persists_and_resets(collector, monkeypatch):
    c, sent = collector
    for i in range(1, 5):
        assert c.main() == 0
        run = last_run(c)
        assert run["status"] == "PARTIAL_SUCCESS" and run["partial_streak"] == i
        details = json.loads(run["details"])
        assert details["SPF"]["status"] == "FAILED"
        assert details["RQSPF"]["complete"] == 1
        assert details["JQS"]["status"] == "NO_GAMES"
        assert len(sent) == int(i >= 3)
    with c.conn() as db:
        payload = db.execute("SELECT payload FROM cpbao_snapshots WHERE market='SPF'").fetchone()[0]
        assert json.loads(payload)[0][3:] == [None] * 3
    with monkeypatch.context() as m:
        m.setattr(odds_board, "fetch_page", lambda market, day: f"<tr><td>{day} 周日 共 0 场</td></tr>")
        assert c.main() == 0
        assert last_run(c)["status"] == "SUCCESS"
    assert c.main() == 0
    assert last_run(c)["partial_streak"] == 1 and last_run(c)["alerted"] == 0


def test_partial_row_counts_even_without_market_failure(collector, monkeypatch):
    c, sent = collector
    monkeypatch.setattr(odds_board, "fetch_page", lambda market, day:
                        page("0 2.01 - 2.95 -1 4.17 3.80 1.57", day=day) if market == "SPF"
                        else f"<tr><td>{day} 周日 共 0 场</td></tr>")
    assert c.main() == 0 and not sent
    run = last_run(c)
    spf = json.loads(run["details"])["SPF"]
    assert run["status"] == spf["status"] == "PARTIAL_SUCCESS"
    assert spf["usable"] == 1 and spf["complete"] == 0 and spf["warnings"]


def test_alert_failure_retries_next_partial_round(collector, monkeypatch, caplog):
    c, sent = collector
    def unavailable(message):
        raise OSError("offline")
    with monkeypatch.context() as m:
        m.setattr(c, "notify", unavailable)
        for _ in range(3):
            assert c.main() == 0
    assert "告警发送失败" in caplog.text and not last_run(c)["alerted"]
    assert c.main() == 0 and len(sent) == 1 and last_run(c)["alerted"]


@pytest.mark.parametrize("bad", ["", "no matches", "all_null"])
def test_no_usable_data_fails_and_alerts(collector, monkeypatch, bad):
    c, sent = collector
    monkeypatch.setattr(odds_board, "fetch_page", lambda market, day:
                        page("-", "-", "-", day=day) if bad == "all_null" else bad)
    assert c.main() == 1 and "FAILED" in sent[0]
    assert last_run(c)["status"] == "FAILED"
    with c.conn() as db:
        assert db.execute("SELECT COUNT(*) FROM cpbao_snapshots WHERE error<>''").fetchone()[0] == 6


def test_db_write_failure_rolls_back_round(collector):
    c, sent = collector
    with c.conn() as db:
        db.execute(c.SCHEMA)
        db.execute(c.RUN_SCHEMA)
        db.execute("""CREATE TRIGGER fail_round BEFORE INSERT ON cpbao_runs
                      BEGIN SELECT RAISE(ABORT, 'write failure'); END""")
    assert c.main() == 1 and "FAILED" in sent[0]
    with c.conn() as db:
        assert db.execute("SELECT COUNT(*) FROM cpbao_snapshots").fetchone()[0] == 0
        assert last_run(c) is None


def test_row_exception_isolated(monkeypatch):
    original = odds_board.quotes

    def broken(row, market):
        if row[0].endswith("001"):
            raise ValueError("bad row")
        return original(row, market)

    monkeypatch.setattr(odds_board, "quotes", broken)
    html = page("0 2.01 3.30 2.95").replace("共 1", "共 2")
    second = html[html.index("<tr><td>周"):].replace("001", "002")
    warnings = []
    games = parse(html.replace("</table>", second), "SPF", DAY, warnings=warnings)
    assert games[0][3:] == [None] * 3 and games[1][3:] == ["2.01", "3.30", "2.95"]
    assert "解析异常" in warnings[0]


def test_explicit_zero_is_not_a_failed_market(collector, monkeypatch):
    c, sent = collector
    monkeypatch.setattr(odds_board, "fetch_page", lambda market, day:
                        "" if market == "SF" else f"<tr><td>{day} 周日 共 0 场</td></tr>")
    assert c.main() == 0 and not sent
    assert last_run(c)["status"] == "PARTIAL_SUCCESS"


def test_critical_error_is_not_partial(collector, monkeypatch):
    c, sent = collector
    def broken(*args, **kwargs):
        raise RuntimeError("internal error")
    monkeypatch.setattr(c, "read_market", broken)
    assert c.main() == 1 and "FAILED" in sent[0]


def test_stale_same_day_and_fallback_are_historical():
    now = datetime.fromisoformat("2026-12-29T21:50:00+08:00")
    row = {"sale_day": "2026-12-29", "observed": "2026-12-29T21:40:00+08:00"}
    assert not odds_board.is_historical(row, row, now)
    assert odds_board.is_historical(row, {"observed": now.isoformat()}, now)
    row["observed"] = "2026-12-29T21:29:59+08:00"
    assert odds_board.is_historical(row, row, now)
