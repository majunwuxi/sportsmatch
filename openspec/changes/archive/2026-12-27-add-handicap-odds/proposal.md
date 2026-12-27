# Proposal

## Why

原有快照只记录足球胜平负、总进球和篮球胜负、大小分。盘口变动后，用户无法回查当时的主队让球数或让分值，也无法核对该盘口对应的赔率。

## What Changes

- 追加竞彩足球让球胜平负与竞彩篮球让分胜负，分别保存主队有符号的让球数、让分值及对应赔率。
- 在最新盘口页展示这两项，保留原四种玩法与历史记录。

## Capabilities

### New Capabilities

- `handicap-odds` 采集、保存并展示竞彩让球和让分盘口。

### Modified Capabilities

无。

## Impact

涉及 odds_board.py、scripts/collect_cpbao.py 和 /odds。沿用彩票宝数据和 cpbao_snapshots 表，无需迁移或修改定时器。
