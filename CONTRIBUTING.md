# Contributing to Stravium

Thank you for your interest in contributing to **Stravium**!

## Development Workflow

1. Fork the repository and create a branch from `main` (e.g. `feat/style-legend` or `fix/wms-bbox`).
2. Keep changes focused and respect service boundaries defined in [AGENTS.md](./AGENTS.md).
   Agent Skill 清单与安装约定见 [docs/agent-skills.md](./docs/agent-skills.md)。
3. Run the relevant checks before opening a Pull Request:
   - **Frontend (`apps/console-web`)**: `corepack pnpm test` and `corepack pnpm build`
   - **Control Plane (`services/console-server`)**: `mvn test`
   - **Map Server (`services/map-server`)**: `ruff check .` and `pytest`
   - **Processor (`services/processor`)**: `ruff check .` and `pytest -m "not integration"`
4. Update documentation if contracts, schemas, or environment switches change (see [docs/README.md](./docs/README.md)).

## Commit & Naming Conventions

- Use **Conventional Commits** (e.g. `feat(console-web): ...`, `fix(map-server): ...`, `docs: ...`, `test: ...`).
- Documentation filenames must use lowercase ASCII **kebab-case** (except standard uppercase files: `README.md`, `AGENTS.md`, `GLOSSARY.md`, `TASKS.md`, `ADR-NNN-*.md`).
- User-facing UI text and error messages must stay plain and concise without exposing internal field names or infrastructure jargon.

## Security Rules

- Never commit `.env` files, real passwords, `JWT_SECRET`, or object storage Access/Secret Keys.
- Never store absolute host paths or allow `..` / `/vsi*` external virtual paths in storage keys.

## License

By submitting a contribution, you agree that your contribution will be licensed under the [Apache License, Version 2.0](./LICENSE).
