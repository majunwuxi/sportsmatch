"""ESPN soccer scoreboard adapter for SportsMatch."""
import re
import threading
import time
import unicodedata
from datetime import date, datetime, timedelta
from urllib.error import HTTPError
from zoneinfo import ZoneInfo

BEIJING = ZoneInfo("Asia/Shanghai")
BASE = 500_000_000_000
URL = "https://site.api.espn.com/apis/site/v2/sports/soccer/all/scoreboard"
_cache = {}
_lock = threading.Lock()
ALIASES = {
    "man utd": "manchester united", "man united": "manchester united",
    "man city": "manchester city", "tottenham hotspur": "tottenham",
    "wolverhampton wanderers": "wolves", "newcastle united": "newcastle",
    "brighton hove albion": "brighton", "nottingham forest": "nottm forest",
    "psg": "paris saint germain",
    "internazionale": "inter", "inter milan": "inter", "ac milan": "milan",
    "atletico de madrid": "atletico madrid",
    "athletic club": "athletic bilbao", "bayern munchen": "bayern munich",
    "bayer leverkusen": "bayer 04 leverkusen", "czech republic": "czechia",
    "as roma": "roma", "real betis balompie": "real betis",
}


def key(name):
    plain = unicodedata.normalize("NFKD", name.casefold())
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    words = re.findall(r"[^\W_]+", plain)
    value = " ".join(w for w in words if w not in {"fc", "afc", "cf"})
    return ALIASES.get(value, value)


def kickoff(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("ESPN kickoff missing timezone")
    return dt.astimezone(BEIJING)


def scoreboard(day, request_json):
    # The Eastern calendar day overlaps two Beijing dates.
    with _lock:
        now = time.monotonic()
        if day in _cache and now - _cache[day][0] < 45:
            return _cache[day][1]
        events = []
        for source_day in (day - timedelta(days=1), day):
            url = f"{URL}?dates={source_day:%Y%m%d}&limit=1000"
            try:
                response = request_json(url)
            except HTTPError as exc:
                with exc:
                    detail = exc.read(300).decode("utf-8", "replace").strip()
                raise RuntimeError(f"ESPN {source_day} HTTP {exc.code}: {detail}") from exc
            daily = response.get("events") if isinstance(response, dict) else None
            if not isinstance(daily, list):
                raise RuntimeError(f"ESPN {source_day} 赛程响应缺少 events")
            events.extend(daily)
        result = {}
        for event in events:
            competitions = event.get("competitions") or []
            if not competitions or not event.get("date") or not event.get("id"):
                continue
            comp = competitions[0]
            when = kickoff(comp.get("date") or event["date"])
            if when.date() != day:
                continue
            teams = {c.get("homeAway"): c for c in comp.get("competitors", [])}
            if not all((teams.get(side, {}).get("team") or {}).get("displayName")
                       for side in ("home", "away")):
                continue
            result[BASE + int(event["id"])] = (when, comp, teams)
        if len(_cache) >= 8:
            _cache.pop(next(iter(_cache)))
        _cache[day] = (time.monotonic(), result)
        return result


def status_code(comp):
    status = comp.get("status") or {}
    info = status.get("type") or {}
    name = info.get("name", "").removeprefix("STATUS_")
    period = int(status.get("period") or 0)
    if name in {"POSTPONED", "DELAYED", "SUSPENDED", "INTERRUPTED"}:
        return "PST" if name == "POSTPONED" else "SUSP"
    if name in {"CANCELED", "CANCELLED", "ABANDONED"}:
        return "ABD" if name == "ABANDONED" else "CANC"
    if info.get("state") == "pre":
        return "NS"
    if name in {"HALFTIME", "HALF_TIME"}:
        return "HT"
    detail = " ".join(str(info.get(k, "")) for k in ("name","description","detail","shortDetail")).upper()
    shootout = period >= 5 or "PEN" in detail or "SHOOTOUT" in detail
    extra = period > 2 or "AET" in detail or "EXTRA" in detail or "OVERTIME" in detail
    if info.get("completed"):
        if any(play.get("shootout") for play in comp.get("details") or []):
            return "PEN"
        if shootout:
            return "PEN"
        if extra:
            return "AET"
        if name in {"FULL_TIME", "FINAL"}:
            return "FT"
        return "TBD"
    if info.get("state") == "in":
        if shootout:
            return "P"
        if extra:
            return "ET"
        return {1:"1H", 2:"2H"}.get(period, "TBD")
    return "TBD"


def fixtures(day, request_json, directory):
    names = {}
    for entry in directory.values():
        name = entry.get("name_en")
        if name:
            names.setdefault(key(name), set()).add(name)
    rows = []
    for fid, (when, comp, teams) in scoreboard(date.fromisoformat(day), request_json).items():
        team_names = {}
        for side, competitor in teams.items():
            name = competitor["team"]["displayName"]
            matches = names.get(key(name), set())
            team_names[side] = {"name": next(iter(matches)) if len(matches) == 1 else name}
        rows.append({"fixture":{"id":fid, "date":when.isoformat(), "status":{"short":status_code(comp)}},
                     "teams":team_names, "league":{"name":comp.get("altGameNote") or "ESPN Soccer"}})
    return sorted(rows, key=lambda row: row["fixture"]["date"])


def score(task, request_json):
    when = kickoff(task["kickoff"])
    events = scoreboard(when.date(), request_json)
    fid = int(task["fixture_id"])
    if fid >= BASE:
        candidates = [events[fid]] if fid in events else []
    else:
        candidates = [item for item in events.values() if item[0] == when]
    matches = []
    for _, comp, teams in candidates:
        if all(key(task[side]) in {key(teams[side]["team"].get(field) or "")
                                   for field in ("displayName","shortDisplayName","name")}
               for side in ("home","away")):
            matches.append((comp, teams))
    if len(matches) != 1:
        raise RuntimeError(f"ESPN 未能唯一核对比赛 {fid}，请核对开赛时间及主客队")
    comp, teams = matches[0]
    status = status_code(comp)
    if status == "TBD":
        raise RuntimeError("ESPN 比赛状态待确认")
    sides = ("home","away")
    goals = {s:None for s in sides}
    if status not in {"NS","PST","CANC","ABD"}:
        for side in sides:
            value = str(teams[side].get("score", ""))
            if not value.isdecimal():
                raise RuntimeError("ESPN 比分缺失")
            goals[side] = int(value)
    half = {}
    full = {}
    if status == "HT":
        half = goals.copy()
    elif status in {"2H","FT","ET","P","AET","PEN"}:
        # ESPN scoreboard details use 45'+N' and 90'+N' for added time.
        counts = {s:0 for s in sides}
        first = counts.copy()
        regular = counts.copy()
        by_id = {str(teams[s]["id"]):s for s in sides}
        for play in comp.get("details") or []:
            if not play.get("scoringPlay") or play.get("shootout"):
                continue
            side = by_id.get(str((play.get("team") or {}).get("id")))
            minute = re.fullmatch(r"(\d+)'(?:\+\d+'?)?", (play.get("clock") or {}).get("displayValue",""))
            if not side or not minute or play.get("scoreValue",1) != 1:
                break
            counts[side] += 1
            if int(minute[1]) <= 45:
                first[side] += 1
            if int(minute[1]) <= 90:
                regular[side] += 1
        else:
            if counts == goals:
                half, full = first, regular
        if status == "FT" and full and full != goals:
            raise RuntimeError("ESPN 完赛状态与进球时间不一致")
        if status in {"ET","P","AET","PEN"} and not full:
            raise RuntimeError("ESPN 无法核实常规时间比分")
    return {"fixture":{"status":{"short":status}}, "goals":goals,
            "score":{"halftime":half,"fulltime":full}, "league":{"name":comp.get("altGameNote")}}
