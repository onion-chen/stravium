# apps/console-web — AGENTS.md

单一前端控制台工程（Vue 3 + TypeScript + Vite + Naive UI + OpenLayers / Cesium / Three.js），本机默认端口 `5173`。全平台规则见根 [../../AGENTS.md](../../AGENTS.md)。

## 常用命令（在本目录执行）

```bash
pnpm dev      # 启动本地开发服务（5173）
pnpm build    # 类型检查与构建（vue-tsc --noEmit && vite build）
```

## 服务特有红线

- 代理配置以 `vite.config.ts` 为准：`/api/v1` → `127.0.0.1:8081`；`/tiles`、`/ogc`、`/terrain`、`/3dtiles`、`/models`、`/gravity`、`/geology`、`/styles` → `127.0.0.1:8082`。
- `GET /internal/auth/check-layer` 仅供网关 `auth_request` 调用，前端禁止直接调用。
- **用户文案大白话原则**：所有界面提示、空状态、校验与错误反馈使用简洁自然的大白话，不暴露内部术语。
- **弹窗动效统一约束**：所有 `NModal`（`preset="card"`）统一继承 `src/assets/main.css` 中的 `.n-modal` 全局动效，禁止在单个组件内重复实现或覆盖 `::before` / `::after`，并保留 `prefers-reduced-motion` 降级。
- 严禁硬编码或提交口令、Token、API Key 与 `.env`。
