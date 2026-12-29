# Proposal

## Why

单场撤盘会让整项胜平负解析失败，单项失败又会触发服务故障。需要保留有效记录并让运维与预测系统准确识别持续缺失、全量失败和历史数据。

## What Changes

- 隔离单场错误，明确空值和停售依据。
- 按轮保存质量统计，分离退出码与业务告警，明确标识历史快照。

## Capabilities

### New Capabilities

- `odds-quality` 覆盖六个市场的采集质量、告警和数据时效。

### Modified Capabilities

无。

## Impact

调整盘口解析、采集脚本及公开页面，新增采集轮次表。保留原始快照和定时器。
