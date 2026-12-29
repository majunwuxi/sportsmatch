"""Collect CPBao sales-day tables and render the latest available observations."""
import json
import logging
import re
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from html import escape
from html.parser import HTMLParser
from urllib.request import urlopen
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")
MARKETS = {
    "SPF": ("竞彩足球 · 胜平负", ("主胜", "平", "客胜")),
    "RQSPF": ("竞彩足球 · 让球胜平负", ("主队让球数", "让胜", "让平", "让负")),
    "JQS": ("竞彩足球 · 总进球", tuple("0123456") + ("7+",)),
    "SF": ("竞彩篮球 · 胜负", ("客胜", "主胜")),
    "RFSF": ("竞彩篮球 · 让分胜负", ("主队让分值", "让分客胜", "让分主胜")),
    "DXF": ("竞彩篮球 · 大小分", ("总分盘口", "大分", "小分")),
}
BASKETBALL = {"SF", "RFSF", "DXF"}
SCHEMA = """CREATE TABLE IF NOT EXISTS cpbao_snapshots (
    sale_day TEXT NOT NULL, market TEXT NOT NULL, observed TEXT NOT NULL,
    payload TEXT NOT NULL, error TEXT NOT NULL,
    PRIMARY KEY (sale_day, market, observed))"""


class Table(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []
        self.rows = []

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.stack.append([])
        elif tag in ("td", "th") and self.stack:
            self.stack[-1].append([])

    def handle_data(self, data):
        if self.stack and self.stack[-1] and data.strip():
            self.stack[-1][-1].append(data.strip())

    def handle_endtag(self, tag):
        if tag == "tr" and self.stack:
            self.rows.append([" ".join(cell) for cell in self.stack.pop()])


def price(value):
    try:
        number = Decimal(value)
        return value if number.is_finite() and number > 0 else None
    except InvalidOperation:
        return None


def quotes(row, market):
    count = len(MARKETS[market][1])
    if market in ("SPF", "RQSPF"):
        # Both sets of prices share the SPF page. Exclude European odds and analysis.
        tokens = " ".join(row[4:-2]).split()
        split = next((i for i, token in enumerate(tokens)
                      if re.fullmatch(r"[+-][1-9]\d*", token)), len(tokens))
        if market == "RQSPF":
            if split == len(tokens):
                return [None] * count
            odds = tokens[split + 1:]
            # In a flattened cell a missing token leaves the outcome ambiguous.
            prices = list(map(price, odds)) if len(odds) == 3 else [None] * 3
            return [tokens[split], *prices]
        if not tokens or tokens[0] != "0":
            return [None] * count
        values = tokens[1:split]
        if len(values) != count:
            return [None] * count
    elif market == "RFSF":
        # CPBao lists the away price first, then the signed home line and home price.
        if len(row) < 7 or not re.fullmatch(r"[+-]\d+(?:\.\d+)?", row[5]):
            return [None] * count
        return [row[5], price(row[4]), price(row[6])]
    else:
        values = row[4:4 + count]
    return list(map(price, values)) + [None] * (count - len(values))


def parse(html, market, day, *, warnings=None):
    def warn(reason):
        logging.warning("%s %s %s", day, market, reason)
        if warnings is not None:
            warnings.append(reason)

    table = Table()
    table.feed(html)
    table.close()
    active = False
    expected = None
    games = {}
    for row in table.rows:
        header = re.search(r"(20\d\d-\d\d-\d\d)\s*周.*?共\s*(\d+)\s*场", " ".join(row))
        if header:
            active = header[1] == day
            if active:
                expected = int(header[2])
            continue
        if not active or not row:
            continue
        number = re.search(r"周[一二三四五六日天]\s*\d{3}(?!\d)", row[0])
        if not number:
            continue
        key = "".join(number[0].split())
        if key in games:
            warn(f"{key} 重复竞彩编号，忽略重复行")
            continue
        if len(row) < 4 or not row[3]:
            warn(f"{key} 缺少对阵信息")
            continue
        labels = MARKETS[market][1]
        try:
            values = quotes(row, market)
        except (ValueError, LookupError, TypeError, ArithmeticError, RuntimeError) as exc:
            warn(f"{key} 解析异常 {type(exc).__name__}")
            values = [None] * len(labels)
        missing = [label for label, value in zip(labels, values) if value is None]
        if missing:
            warn(f"{key} 缺少报价 " + "、".join(missing))
        games[key] = [key, row[1], row[3], *values]
    if expected is None or (expected and not games) or (expected == 0 and games):
        raise ValueError(f"销售日或场数未确认（页面 {expected}，读取 {len(games)}）")
    if expected != len(games):
        warn(f"场数不符，页面 {expected}，读取 {len(games)}")
    return list(games.values())


def fetch_page(market, day):
    sport = "jclq" if market in BASKETBALL else "jczq"
    url = (f"https://www.cpbao.com/{sport}/scheme!editNew.action"
           f"?matchDate={day.replace('-', '')}&passMode=PASS&playType={market}")
    with urlopen(url, timeout=20) as response:
        raw = response.read()
        charset = response.headers.get_content_charset()
    meta = re.search(rb"""charset\s*=\s*["']?([\w-]+)""", raw[:8192], re.I)
    return raw.decode(charset or (meta[1].decode() if meta else "utf-8"))


def collect(market, day, *, pages=None, warnings=None):
    source = "SPF" if market == "RQSPF" else market
    if pages is None:
        pages = {}
    key = (source, day)
    if key not in pages:
        pages[key] = fetch_page(source, day)
    return parse(pages[key], market, day, warnings=warnings)


def is_historical(row, latest, now):
    if row["observed"] != latest["observed"] or row["sale_day"] != now.date().isoformat():
        return True
    try:
        observed = datetime.fromisoformat(row["observed"])
    except ValueError:
        return True
    return observed.tzinfo is None or not timedelta(0) <= now - observed <= timedelta(minutes=20)


def board(db):
    now = datetime.now(TZ)
    day = now.date().isoformat()
    sections = []
    for market, (name, labels) in MARKETS.items():
        where = " FROM cpbao_snapshots WHERE market=? AND sale_day<=? "
        newest = " ORDER BY sale_day DESC, observed DESC LIMIT 1"
        params = (market, day)
        latest = db.execute("SELECT observed,error,payload" + where + newest, params).fetchone()
        row = db.execute("SELECT sale_day,observed,payload" + where +
                         "AND error='' AND payload<>'[]'" + newest, params).fetchone()
        section = f"<section><h2>{name}</h2>"
        if latest and latest["error"]:
            section += "<p>本轮采集失败</p>"
        elif latest and latest["payload"] == "[]":
            section += "<p>最近一次采集为 0 场</p>"
        if row:
            games = json.loads(row["payload"])
            if is_historical(row, latest, now):
                section += "<p><strong>历史盘口，非实时数据</strong></p>"
            if any(None in game or "—" in game for game in games):
                section += "<p>部分报价缺失</p>"
            section += f"<p>销售日 {escape(row['sale_day'])} · 采集于 {escape(row['observed'][:19].replace('T', ' '))} · {len(games)} 场</p>"
            if games:
                order = "客队 vs 主队" if market in BASKETBALL else "主队 vs 客队"
                section += "<div><table><thead><tr>" + "".join(f"<th>{x}</th>" for x in ("竞彩编号","赛事",order,*labels)) + "</tr></thead><tbody>"
                for game in games:
                    section += "<tr>" + "".join(f"<td>{escape(v) if v is not None else '—'}</td>" for v in game) + "</tr>"
                section += "</tbody></table></div>"
        else:
            section += "<p>暂无历史盘口</p>"
        sections.append(section + "</section>")
    return """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="60"><title>最新盘口 · 比赛监测</title>
<style>*{box-sizing:border-box}body{font:16px/1.5 system-ui,sans-serif;background:#f4f7f5;color:#17352c;max-width:1250px;margin:auto;padding:24px}a{color:#17654e}h1{margin-bottom:0}p{color:#476457}section{background:white;border:1px solid #d8e3db;border-radius:12px;margin:20px 0;padding:16px}h2{font-size:1.15rem;margin:0}section div{overflow:auto}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}td,th{padding:8px;text-align:left;white-space:nowrap;border-bottom:1px solid #dee8e0}th{background:#eef4ef}</style>
<body><main><a href="/">← 比赛监测</a><h1>最新盘口</h1>""" + "<p>北京时间 · 来源 彩票宝 · — 表示暂无报价</p><p>盘口以主队为准，负号表示主队让球或让分，正号表示主队受让。</p>" + "".join(sections) + "</main></body></html>"
