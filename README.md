# Match Monitor

A Chinese-language football, NBA, and WNBA match monitoring dashboard using API-Football, BallDontLie, and Telegram, with persisted match tasks and Chinese Sports Lottery settlement.

## Status

The dashboard is published as an owner-private ChatGPT Site. Its always-on scheduler runs in a separate `sportsmatch-web.service` on `amstd`. Never alter the existing `napoli-monitor.service`.

## Features

- Search fixtures by date and team name using API-Football; show the competition to distinguish youth and senior teams
- Search NBA and WNBA games by date and team in English or Chinese through BallDontLie
- Default basketball monitoring's first check to 2 hours 30 minutes after kickoff
- Settle the four single-game JC Basketball markets: result, handicap result, over/under total, and winning margin; use the final score including overtime
- Create 2–8 game basketball parlays with system-pass combinations, mixed basketball markets, per-leg ticket lines/SP, and shared NBA/WNBA score monitors; football and basketball legs cannot be mixed on one ticket
- Maintain all 30 NBA and 15 current WNBA teams with Chinese names and official CDN logos
- Request and store fixture kickoff timestamps in `Asia/Shanghai`; display every kickoff with an explicit Beijing-time label
- Create monitoring tasks with start time (Asia/Shanghai) and interval; multiple matches supported
- Create standalone pass-ticket monitors by adding match legs from fixture search or parsing ticket/OCR text into a review table; bind every leg to an API-Football or BallDontLie fixture before creating it
- Reuse any existing match watcher for parlay legs, regardless of whether that watcher tracks correct score, result, handicap, total goals, or half/full time; missing fixtures receive one score-only watcher
- Set pass type and multiples, calculate system-pass combinations, stake, and per-combination payout; settle each winning combination separately and report combined return/net profit
- Require manual confirmation before voiding an invalid or abandoned fixture; Telegram reports changes when the ticket settles
- Show upcoming tasks first in kickoff-time order; hide finished matches 24 hours after the backend first confirms their terminal result
- Import/export ticket JSON; support `胜平负`, `让球胜平负`, 31 correct-score selections including `胜其他`, `平其他`, `负其他` and the equivalent `其它` spellings, `总进球`, and `半全场`
- Simulate manually by market, or upload a soccer betting-page screenshot or Chinese Sports Lottery basketball receipt for browser-local OCR; review every selection and SP, then balance a shared ¥2-unit budget
- Build a per-screenshot list of every recognized exact-score option with SP, separate from the user's selected bets; `胜其它`/`负其它` settle only when the final score is not in that confirmed list
- Show live scores separately from the 90-minute settlement score so extra time and penalties do not change JCZQ results
- Check scores on a persistent SQLite- or PostgreSQL-backed schedule; Telegram alerts at first check, score changes, and full time
- HTTP Basic authentication; API keys only from server environment variables
- Keep BallDontLie requests at least 12.5 seconds apart to stay within its documented Free-plan rate limit
- API daily call budget guard and graceful error recording

Basketball ticket JSON records the ticket's actual SP and, for handicap/total markets, its signed home adjustment or points line. Basketball pass tickets reuse existing match monitors when possible and default new match monitors to kickoff plus 150 minutes. See `.env.example`, `app.py` and `DEPLOY.md`.

ChatGPT Sites can be evaluated for the frontend, but this Python background scheduler requires an always-on runtime. See `SITES.md`.

## 竞彩盘口

`python -m scripts.collect_cpbao` 从彩票宝采集竞彩足球胜平负、让球胜平负、总进球和竞彩篮球胜负、让分胜负、大小分。每轮按销售日、玩法和时间追加到 `cpbao_snapshots`。公开页面 `/odds` 显示各玩法最近一次有比赛的成功快照。

盘口以主队为准，负号代表主队让球或让分，正号代表主队受让。快照中，竞彩编号、赛事、对阵之后的列依次为

| 玩法 | 对阵顺序 | 盘口及赔率 |
| --- | --- | --- |
| RQSPF 让球胜平负 | 主队 vs 客队 | 主队让球数、让胜、让平、让负 |
| RFSF 让分胜负 | 客队 vs 主队 | 主队让分值、让分客胜、让分主胜 |

### 采集质量与告警

采集器在同一事务内追加六个市场快照和一条 `cpbao_runs` 记录。查询最近一轮可使用

```sql
SELECT finished, sale_day, status, partial_streak, alerted, details
FROM cpbao_runs ORDER BY finished DESC LIMIT 1;
```

| 整轮状态 | 判断条件 | 退出码 |
| --- | --- | --- |
| SUCCESS | 全部市场正常，包含明确标注当天 0 场的 NO_GAMES | 0 |
| PARTIAL_SUCCESS | 部分场次或市场异常，至少一项未失败 | 0 |
| FAILED | 六项全部失败、数据库写入失败或关键异常 | 1 |

只有目标销售日明确标记零场且无赛事行才视为正常空场。页面为空、日期无法确认或有比赛却没有有效赔率都属于市场失败。部分市场正常零场而其他市场失败时，整轮为 PARTIAL_SUCCESS，可能没有可用于预测的比赛。

`details` 是以市场代码为键的 JSON，包含市场状态、观测时间 observed、识别场数 rows、有可用赔率场数 usable、完整场数 complete、警告列表 warnings 和错误 error。预测端应按 sale_day、市场代码、observed 精确匹配本轮快照，过滤失败市场、缺失字段和过期数据。新快照缺失字段为 JSON null，旧记录可能使用破折号。页面回退、跨日或超过 20 分钟时显示历史标识并保留原时间，不能用旧价补齐本轮。

用 `journalctl -u sportsmatch-odds.service -n 100 --no-pager` 查看警告与整轮摘要，括号为完整场数与识别场数。连续 3 轮部分成功触发 ODDS_ALERT，复用现有 Telegram 配置。送达后本段连续异常不再重复发送，未送达则在下一次部分成功时重试。非部分成功轮次会重置计数。整轮失败立即告警。数据库故障可能无法留下本轮记录，需同时监控退出码和日志。未配置 Telegram 时只有日志告警。

首次发布先重启新版网页服务，再运行新版采集器。若回滚采集器，保留兼容 null 的页面渲染代码。无需改动定时器。

## ChatGPT Site

The owner-private Sites dashboard lives under `site/`; see SITES.md and TEST_REPORT.md. Screenshot and basketball receipt OCR run in the user's browser and only send reviewed bet data to the backend; the image itself is not uploaded. Basketball receipt parsing extracts its market, teams, selection, SP, issue and total stake; the sample currently verified is a winning-margin receipt. The parlay text parser also runs locally and requires each team to be bound to a real fixture. The editable exact-score list is built from all recognized exact-score/SP candidates, not only selected bets. PaddleOCR.js 0.4.2 with PP-OCRv5 runs as the primary browser OCR engine; its package, model files, and WASM runtime are fetched from pinned public CDNs on first use. Tesseract.js remains a fallback. Confirm every parsed market, selection, SP and (when using an “other” score bet) the complete exact-score list before creating a monitor. The backend does not scrape NetEase or fetch official odds. After backend changes, follow DEPLOY.md to restart only `sportsmatch-web.service`.
