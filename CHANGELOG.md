# Changelog

## v0.2.0 — 2026-11-30

守卫：按设备 × 服务 × 路径的访问策略与限流。

- 策略规则：`device / service / path` 支持 fnmatch 通配，`methods` 可限定方法，按顺序先命中先返回；默认策略可设为 `allow` 或 `deny`
- 限流：按「设备 × 服务」做滑动窗口计数，超限返回 429；`gate policy limit` 配置，0 表示关闭
- 被策略拒绝/限流也写审计（403 / 429）
- CLI：`gate policy ls / add / rm / default / limit`
- 控制台与文档同步更新；59 个测试

## v0.1.0 — 2026-11-30

第一个版本：本机服务的门厅。

- 反向代理：按路径前缀把请求转发到上游服务，支持前缀剥离、查询串、流式响应、请求体上限和上游错误映射（502/504）
- 设备身份：每台设备一个一次性 token（库里只存 SHA-256），随时吊销；设备名注入上游 `X-Neko-Gate-Device`
- 服务鉴权模式：`device` / `none` / `admin`
- 审计日志：每次请求记录时间、设备、服务、方法、路径、状态、字节数、耗时、来源地址
- 管理 API：服务、设备、审计、统计；`/api/v1/health` 免鉴权
- 控制台：服务、设备（可添加/吊销）、审计、统计一页看完；回环访问自动带入 admin token
- CLI：`gate init / add / ls / rm / dev / serve / audit / check / token`
- 测试：46 个（配置、设备、审计、代理端到端、管理 API、CLI）
