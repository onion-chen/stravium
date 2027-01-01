# Agent Skills 使用说明

| 属性 | 内容 |
|---|---|
| 文档版本 | v1.0 |
| 更新日期 | 2027-01-01 |
| 文档状态 | 现行真源 |
| 适用范围 | 参与 `stravium` 开发的开发者与 Agent 客户端（Codex / OpenCode / Claude Code 等） |

本文件约定项目开发中使用的 Agent Skill 范围、仓库内对应资产以及安装/版本原则。项目约束始终以仓库内 [AGENTS.md](../AGENTS.md)、子服务 `AGENTS.md` 与 `docs/` 为准，不能依赖某个开发者本机安装的全局 Skill。

## 1. 仓库收录原则

- **进入仓库**：项目规范、设计上下文、接口契约、项目专属脚本与项目专属 Skill。
- **不进入仓库**：第三方通用 Skill 的完整副本、个人全局 Skill 目录、个人 Hooks/记忆/凭据。
- 第三方 Skill 由各开发者通过自己的 Agent 客户端或团队技能库安装；如团队需要固定版本，在 PR 或本文档中记录来源与 commit，不要在仓库里复制整包。

## 2. 推荐的通用 Skill

| 场景 | Skill | 仓库内配合入口 |
|---|---|---|
| 新功能 / 复杂校验逻辑 | `tdd` | 先写失败测试，再最小实现；`apps/console-web` 用 Vitest |
| 疑难 Bug / 联调报错 | `diagnosing-bugs` | 先复现定位根因，再修复 |
| 拆解大文件 / 模块边界 | `codebase-design` | 参考 [architecture/overview.md](./architecture/overview.md) 与契约文档 |
| 改动后自审 | `code-review` | 按仓库规范 + 原始需求双轴复核 |
| 合并 / 重要提交前收口 | `verification-loop` | 跑构建、类型、测试、安全扫描与 diff 检查 |
| 架构取舍记录 | `architecture-decision-records` | 在 `docs/adr/` 新增/更新 ADR |
| 新增或统一领域名词 | `domain-modeling` | 更新 [GLOSSARY.md](./GLOSSARY.md) |
| 复杂需求 / 大改前对齐 | `grilling` | 先消解关键假设，再修改生产代码 |
| 多阶段流程编排与技能路由 | `onion` | 按问题意图与范围路由至 `mattpocock/skills`、`ECC` 与 `impeccable`，执行 Phase 0-4 验证门禁 |
| 前端 UI/UX 与文案审查 | `impeccable` | 配合 [DESIGN.md](../DESIGN.md)、[PRODUCT.md](../PRODUCT.md) 与 `.impeccable/` 上下文 |

## 3. 架构与规范上下文（随仓库提交）

使用上述 Skill 前，优先阅读仓库内已提交的上下文文件：

- 根 [AGENTS.md](../AGENTS.md) 与 4 份子服务 `AGENTS.md`：边界、红线、常用命令、Skill 路由。
- [PRODUCT.md](../PRODUCT.md)：产品定位、用户与品牌承诺。
- [DESIGN.md](../DESIGN.md)：设计系统、组件与文案禁用项；配套令牌在 `.impeccable/`。
- [docs/README.md](./README.md)、[docs/contracts/](./contracts/)、[docs/GLOSSARY.md](./GLOSSARY.md)、[docs/adr/](./adr/README.md)。

## 4. 项目专属检查与脚本

- 前端文案防回归：`apps/console-web/scripts/check-user-copy.mjs`，在 `apps/console-web` 下运行 `corepack pnpm check:copy`；`corepack pnpm test` 已自动包含该检查。
- 前端常规验证：`corepack pnpm typecheck`、`corepack pnpm test`、`corepack pnpm build`。
- 后端/出图/计算服务验证命令见各服务 `AGENTS.md` 与 `CONTRIBUTING.md`。

## 5. 安装与版本约定

1. 确认所使用的 Agent 客户端已启用 Skills 能力，并加载团队统一技能库中的对应 Skill。
2. 本仓库不保证开发者本机已安装某个全局 Skill；因此重要规范（例如文案红线、接口契约、验证命令）必须能在仓库文档或脚本中直接查到并执行。
3. 引入新的第三方 Skill 时，在 PR 描述中说明：用途、来源、版本/commit、许可证及是否需要额外 Hooks。
4. 项目专属 Skill 如需提交，放在项目约定位置（例如 `.agents/skills/`），并保持轻量、无个人凭据、无本地绝对路径。
