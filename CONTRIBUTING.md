# Contributing

## Development Setup

```bash
# Install uv and Python deps
uv sync --group dev

# Install frontend deps
npm ci
```

## Running Tests

```bash
# Python
uv run pytest

# Python with coverage
uv run pytest --cov

# Frontend
npm run test

# All tests
uv run pytest && npm run test
```

## Code Quality

```bash
# Python (ruff is included in the dev dependency group)
uv run ruff check .

# Frontend
npm run lint      # ESLint
npm run typecheck  # vue-tsc
npm run format     # Prettier
```

## Before Committing

1. Run `uv run pytest && npm run test` — all must pass
2. Run `uv run ruff check . && npm run lint && npm run typecheck` — 0 errors expected
3. `web/static/` (the frontend build) is gitignored, not committed — `./serve` and the Dockerfile build it themselves, so there's nothing to build-and-commit here anymore

## Commit Conventions

Use [Conventional Commits](https://www.conventionalcommits.org/):

- `feat:` — new feature
- `fix:` — bug fix
- `refactor:` — code change without feature/fix
- `test:` — add or fix tests
- `chore:` — tooling, CI, dependencies
- `docs:` — documentation

## Branch Strategy

Create feature branches from `main`:

```bash
git checkout main && git pull
git checkout -b feat/your-feature
# ... work, commit, push ...
gh pr create
```
