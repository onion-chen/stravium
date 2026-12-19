# AGENTS.md

本文件为在本仓库协作的 AI Agent 提供项目概览、常用命令、分层约定与核心约束。

## 项目概览

**Onion Code Lab Server**（`com.onion:onion-code-lab-server`）是 GIS 个人博客与作品集的后端服务。

| 维度 | 技术选型 |
|---|---|
| 语言 / 构建 | Java 25、Maven |
| 框架 | Spring Boot 4.2.0（webmvc、validation、actuator、test） |
| 安全 / 鉴权 | Spring Security 7（无状态）+ jjwt 0.13.0（HS256） |
| 限流 | Bucket4j 8.10.1（内存）/ Spring Data Redis（集群可切换） |
| 对象存储 | AWS SDK v2 S3（`local` / `s3` 双模式，默认对接 RustFS） |
| 消息队列 | Spring AMQP（`postgres` 轮询 / `rabbitmq` Outbox 双模式） |
| 持久层 / 迁移 | MyBatis-Plus 3.5.18（boot4 starter + jsqlparser）、Flyway |
| 数据库 | PostgreSQL 18 + PostGIS 3.7 + pg_trgm（外部实例） |
| 接口文档 | springdoc-openapi 3.2.1（`/swagger-ui.html`、`/v3/api-docs`） |
| 代码格式 | Spotless `google-java-format` 2.0.0 + `removeUnusedImports` |

## 常用命令与环境

### Maven 命令

```bash
# 编译
mvn -q -DskipTests compile

# 代码格式化 / 校验（verify 阶段会自动执行 spotless:check）
mvn spotless:apply
mvn spotless:check

# 纯切片测试（不依赖数据库）
mvn test -Dtest=ApiEnvelopeTest

# 全量测试（需要可达的 PostgreSQL + PostGIS 实例）
mvn test

# 完整构建门禁（编译 + 测试 + Spotless 检查 + 打包）
mvn verify

# 跳过测试打包（产物：target/onion-code-lab-server-0.0.1-SNAPSHOT.jar）
mvn -DskipTests package
```

### 环境变量

敏感信息一律经环境变量注入，参考 [deploy/.env.example](deploy/.env.example)：

| 变量 | 说明 | 默认值 |
|---|---|---|
| `DB_HOST` / `DB_PORT` / `DB_NAME` / `DB_USER` | 数据库连接信息 | `192.168.150.128` / `5432` / `onion_code_lab` / `postgres` |
| `DB_PASSWORD` | 数据库密码（必填） | 无 |
| `JWT_SECRET` | HS256 签名密钥，**不少于 32 字节**（缺失启动失败） | 空 |
| `ADMIN_INIT_USERNAME` / `ADMIN_INIT_PASSWORD` | 首次启动种子管理员（`users` 表非空时忽略） | 空 |
| `UPLOAD_DIR` | 上传图片落盘目录（容器内建议 `/data/uploads`） | `./uploads` |

> `*IntegrationTest` 会连接真实外部 PostgreSQL + PostGIS 实例，并在上下文启动时由 Flyway 自动执行迁移。

## 包结构与分层约定

根包为 `com.onion.codelab`。控制器、服务、Mapper 与实体统一按 `open`、`auth`、`admin` 三个领域分包，**禁止跨域平铺**：

- `open`：公开读接口（文章、标签、足迹点、项目、ping），匿名放行
- `auth`：登录、当前用户、令牌与限流，仅 `/api/v1/auth/login` 放行
- `admin`：后台管理（文章、标签、项目、上传），全部需 Bearer JWT

| 包路径 | 职责与边界 |
|---|---|
| `controller/{open,auth,admin,internal}` | 路由、参数绑定、Jakarta 校验、返回 `ApiResponse<T>`（`internal` 仅供可信网关调用）；禁止写业务逻辑、直连数据源或直出 PO |
| `storage` | `ObjectStorageClient`、`StorageProperties`、`LocalObjectStorageClient`、`S3ObjectStorageClient`（屏蔽本地与 RustFS/S3 差异） |
| `service/{open,auth,admin}` | 业务接口定义；实现类统一放各自 `impl/` 子包，承载业务规则、事务边界与 PO/VO 转换 |
| `mapper/{open,auth,admin}` | MyBatis-Plus `BaseMapper`；复杂 SQL（join、PostGIS 空间过滤、pg_trgm 检索、聚合）收敛在 `src/main/resources/mapper/*.xml` |
| `entity/{open,auth,admin}` | 领域 PO 及 `dto/`、`vo/` 子包；共享视图（如 `PageResult`）放在 `entity/common/vo` |
| `common`、`common/page` | `ApiResponse`、`ErrorCode`、`BizException`、`GlobalExceptionHandler`、`TraceId`、`TraceIdFilter`、`ClientIpResolver`、`SqlLikeUtils`、`PageQuery`、`PageUtils`；不依赖业务域 |
| `config` | `SecurityConfig`、`MybatisPlusConfig`、`WebMvcConfig` |
| `security` | `JwtService`、`JwtAuthenticationFilter`、`RestSecurityErrorWriter`（不查询业务表） |
| `mybatis` | `StringArrayTypeHandler`（`text[]`）、`DoubleArrayTypeHandler`（`float8[]`） |

关键资源路径：

- 配置：[src/main/resources/application.yml](src/main/resources/application.yml)
- 迁移脚本：`src/main/resources/db/migration/`（`V1__init.sql`、`V2__comments.sql`、`V3__gis_catalog.sql`）
- Mapper XML：`src/main/resources/mapper/`（`LocationReadMapper.xml`、`PostReadMapper.xml`、`ProjectReadMapper.xml`、`TagReadMapper.xml`）
- 部署文件：`deploy/`（`nginx.conf`、`deploy-onion.sh`、`fix-ipv4.sh`、`registries.conf`、`.env.example`）

## 核心开发约束

### 代码风格
- **不使用 Lombok**：依赖采用构造器注入；DTO / VO / `ApiResponse` / `PageQuery` 优先使用 Java `record`。
- **注释语言**：类与关键方法编写中文 Javadoc，业务分支编写中文行内说明。
- **格式门禁**：修改 Java 代码后需满足 Spotless（`google-java-format` 2.0.0 + `removeUnusedImports`），提交前建议运行 `mvn spotless:check` 或 `mvn verify`。

### 事务、数据访问与迁移
- 事务边界放在 `service` 实现类：读方法使用 `@Transactional(readOnly = true)`，写方法使用读写事务。
- 数据访问一律走 MyBatis-Plus / Mapper XML，**禁止**引入 `JdbcTemplate`、JPA 或裸 JDBC。
- Mapper XML 参数**一律使用 `#{}` 预编译绑定**，禁止使用 `${}` 拼接用户输入。
- Flyway 迁移脚本**只增不改**，严禁修改已发布的 `V1__init.sql`、`V2__comments.sql`、`V3__gis_catalog.sql`。
- `post_locations.geom` 由数据库 `BEFORE INSERT OR UPDATE` 触发器自动生成（SRID 4326 `geography`），应用层仅维护 `lng` / `lat`。

### 统一响应、错误码与分页
- 所有接口（包括 `401` / `403` 安全错误）必须返回统一响应体 `ApiResponse(code, message, data, traceId)`，成功 `code` 为 `0`、`message` 为 `"ok"`。
- `TraceIdFilter` 读取/生成 `X-Trace-Id`（校验格式 `[A-Za-z0-9._-]{1,64}`，非法值重新生成 UUID 防日志注入）写入 MDC 并回填响应头，保证响应头与响应体 `traceId` 一致。
- 业务异常统一抛出 `BizException(ErrorCode)`，常用错误码：`40001`（参数错误）、`40101`（未认证/凭证无效）、`40301`（无权限）、`40401`（资源不存在）、`40901`（唯一键冲突）、`41301`（文件超限）、`41501`（类型不支持）、`42901`（登录限流）、`50000`（未捕获异常）。
- 分页统一通过 `PageQuery.of(page, size)` 收敛（页码 ≥ 1，页大小 1–100，默认 1 / 10），并用 `PageUtils.of(...)` 转为 `PageResult(list, total, page, size)`。

### 上传与安全
- 上传接口容器层限制 6MB（`spring.servlet.multipart`），业务层限制 5MB（`app.upload.max-size`）并返回 `41301`；MIME 白名单仅允许 `jpeg`、`png`、`webp`（否则 `41501`），且校验文件头魔数与声明类型一致；落盘采用 32 位无横线 UUID + 扩展名并做目录穿越校验；nginx `/uploads/` 附加 `X-Content-Type-Options: nosniff`。
- 认证为无状态 JWT（HS256，有效期 2 小时，无刷新令牌，不支持吊销，subject 为用户名）；口令编码使用 BCrypt 强度 10，登录失败统一提示避免枚举；按 IP 每分钟最多 5 次失败（`LoginRateLimiter`，闲置 2 分钟淘汰，容量上限满时新 IP 共享兜底桶），客户端 IP 仅信任回环代理（nginx）传入的 `X-Real-IP`，不读取 `X-Forwarded-For`。
- **严禁**将真实密码、`JWT_SECRET` 或 `.env` 文件提交到仓库。

## 文档索引（契约先行）

项目遵循契约先行原则，涉及接口契约、表结构、错误码、事务或安全策略变更时，需同步回写对应设计文档：

- [docs/01-需求分析说明书.md](docs/01-需求分析说明书.md) — 业务需求与范围
- [docs/02-概要设计说明书.md](docs/02-概要设计说明书.md) — 总体架构、技术选型、错误码与安全概览
- [docs/03-详细设计说明书.md](docs/03-详细设计说明书.md) — 包结构、关键类、事务、分页、鉴权、上传与地理实现细则
- [docs/04-数据库设计说明书.md](docs/04-数据库设计说明书.md) — 表结构、索引、触发器与迁移规范
- [docs/05-接口设计文档.md](docs/05-接口设计文档.md) — 全部 `/api/v1/**` 端点契约与示例
- [docs/06-原型设计说明书.md](docs/06-原型设计说明书.md) — 前台/后台原型说明
- [docs/07-测试计划与用例.md](docs/07-测试计划与用例.md) — 测试策略、TC-01～TC-34 用例矩阵与覆盖目标
- [docs/08-部署与运维手册.md](docs/08-部署与运维手册.md) — 部署与运维说明
- [docs/09-GIS微服务与集群架构设计说明书.md](docs/09-GIS微服务与集群架构设计说明书.md) — GIS 三服务拆分（GDAL + Mapnik + RustFS）、数据/消息契约与单机/企业集群架构
- [deploy/README.md](deploy/README.md) — rootless podman + host 网络部署步骤（nginx `8088`、site `3100`、server `8081`、PostgreSQL `5432`）
