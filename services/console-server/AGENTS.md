# services/console-server — AGENTS.md

控制面后端（Java 25 / Spring Boot 4.2 / MyBatis-Plus / Flyway），本机默认端口 `8081`。全平台规则见根 [../../AGENTS.md](../../AGENTS.md)。

## 常用命令（在本目录执行）

```bash
mvn -q -DskipTests compile        # 编译
mvn spotless:apply                # 格式化
mvn spotless:check                # 格式校验（提交前必过）
mvn test -Dtest=ApiEnvelopeTest   # 纯切片测试（无数据库）
mvn verify                        # 全量测试（需 PostGIS + DB_PASSWORD + JWT_SECRET）
```

## 服务特有红线

- **不使用 Lombok**，全部构造器注入；类与关键方法写中文 Javadoc；提交前必须通过 `mvn spotless:check`。
- 持久层仅用 MyBatis-Plus / Mapper XML（禁 `JdbcTemplate`、JPA、裸 JDBC，XML 参数一律 `#{}`）；Flyway 脚本只增不改。
- `ClientIpResolver` 仅信任 `app.security.trusted-proxies` 传来的 `X-Real-IP`，禁读 `X-Forwarded-For`。
- `TraceIdFilter` 校验 `[A-Za-z0-9._-]{1,64}`；`ObjectStorageClient` 校验相对 Key 禁 `..` 与 `/vsi`。
- **OpenAPI 中文描述规范**：Controller（`@Tag`、`@Operation`）、参数（`@Parameter`）、请求 DTO（`@Schema`）均须中文描述，新增同步纳入 `OpenApiConfigTest`。
- 本机联调修改后端代码后必须重打包重启，并通过 `GET http://127.0.0.1:8081/api/v1/ping` 探活。
