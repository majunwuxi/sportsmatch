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
    assert parse(page("0 1.50 3.30 4.10"), "RQSPF", DAY)[0][3:] == ["—"] * 4
    assert parse(page("0 未开售 +1 2.30 - 2.90"), "RQSPF", DAY)[0][3:] == ["+1", "2.30", "—", "2.90"]
    assert parse(page("0 -1 2.30 2.90"), "RQSPF", DAY)[0][3:] == ["-1", "—", "—", "—"]


@pytest.mark.parametrize("line", ["-4.5", "+1.5"])
def test_basketball_keeps_home_line_and_away_first_prices(line):
    assert parse(page("1.75", line, "1.65"), "RFSF", DAY)[0][3:] == [line, "1.75", "1.65"]


@pytest.mark.parametrize("line", ["", "未开售", "1.75", "NaN"])
def test_invalid_line_does_not_leave_detached_prices(line):
    assert parse(page("1.75", line, "1.65"), "RFSF", DAY)[0][3:] == ["—"] * 3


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
    assert collect_cpbao.main() == 1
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
    assert "-4.5" not in html
