# ADR-002：单机与 K8s 集群一套代码环境变量切换

- **状态**：已采纳（2026-12-31）

## 背景
平台需要在本机/单机环境低成本运行，同时保留未来平滑部署到企业级 K8s 集群的能力。

## 决策
严禁在业务代码中硬编码 K8s 私有 API；仅通过 5 个环境变量切换单机与集群模式：
- `STORAGE_TYPE`（`local` / `s3`）
- `RATE_LIMIT_STORE`（`memory` / `redis`）
- `QUEUE_BACKEND`（`postgres` / `rabbitmq`）
- `FLYWAY_ENABLED`（`true` / `false`）
- `TRUSTED_PROXIES`（本机回环 / 网关 CIDR）

## 备选方案
- **维护两套部署分支**：长期必然漂移，已否决。

## 后果
- 本机无需强依赖 RabbitMQ/Redis 即可启动联调；
- 所有新增基础设施能力必须同时考虑单机降级路径。
