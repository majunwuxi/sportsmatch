"""Probe whether this host can read official China Sports Lottery odds APIs.

Run on the target host:  python scripts/probe_sporttery_odds.py
It only performs GET requests and prints a short report; nothing is stored.
"""
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

BEIJING = ZoneInfo("Asia/Shanghai")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
HEADERS = {
    "User-Agent": UA,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Referer": "https://www.sporttery.cn/",
    "Origin": "https://www.sporttery.cn",
    "Connection": "close",
}

BASKETBALL_POOLS = "mnl,hdc,hilo,mnl"
FOOTBALL_POOLS = "had,hhad,ttg,crs,hafu"

TARGETS = [
    ("football list", "https://webapi.sporttery.cn/gateway/jc/football/getMatchListV1.qry",
     {"clientCode": "3001", "provinceId": "0", "poolCode": FOOTBALL_POOLS}),
    ("basketball list", "https://webapi.sporttery.cn/gateway/jc/basketball/getMatchListV1.qry",
     {"clientCode": "3001", "provinceId": "0", "poolCode": BASKETBALL_POOLS}),
    ("football page", "https://www.sporttery.cn/jc/jczq/", None),
]


def probe(label, url, params):
    if params:
        url = url + "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            body = response.read(600_001)
            text = body.decode(response.headers.get_content_charset() or "utf-8", "replace")
            status = response.status
            content_type = response.headers.get("content-type", "")
    except urllib.error.HTTPError as error:
        print(f"[HTTP {error.code}] {label}  <- {url}")
        return None
    except Exception as error:  # noqa: BLE001 - diagnostic script
        print(f"[{type(error).__name__}] {label}  <- {url}\n    {error}")
        return None
    print(f"[{status} {content_type.split(';')[0]}] {label}  {len(body)} bytes")
    return text


def main():
    print("now:", datetime.now(BEIJING).isoformat(timespec="seconds"))
    payloads = {}
    for label, url, params in TARGETS:
        payloads[label] = probe(label, url, params)

    football = payloads.get("football list")
    if football:
        try:
            data = json.loads(football)
        except json.JSONDecodeError:
            print("\nfootball list is not JSON; first 300 characters:\n", football[:300].replace("\n", " "))
        else:
            value = (data.get("value") or {})
            matches = value.get("matchInfoList") or value.get("matchList") or []
            total = sum(len(day.get("subMatchList") or []) for day in matches) if matches else 0
            print(f"\nfootball: success={data.get('success')} errorCode={data.get('errorCode')} "
                  f"days={len(matches)} matches={total}")
            print("sample keys:", sorted((matches[0].get("subMatchList") or [{}])[0].keys())[:30]
                  if matches else "-")

    basketball = payloads.get("basketball list")
    if basketball:
        try:
            data = json.loads(basketball)
        except json.JSONDecodeError:
            print("\nbasketball list is not JSON; first 300 characters:\n",
                  basketball[:300].replace("\n", " "))
        else:
            value = (data.get("value") or {})
            matches = value.get("matchInfoList") or value.get("matchList") or []
            total = sum(len(day.get("subMatchList") or []) for day in matches) if matches else 0
            print(f"basketball: success={data.get('success')} errorCode={data.get('errorCode')} "
                  f"days={len(matches)} matches={total}")

    page = payloads.get("football page")
    if page:
        lowered = page.lower()
        print("\nfootball page markers:",
              {key: (key in lowered) for key in ("竞彩足球", "让球", "sp", "胜平负")})
    return 0


if __name__ == "__main__":
    sys.exit(main())
