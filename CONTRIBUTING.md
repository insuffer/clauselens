# Contributing

Thanks for your interest in clauselens. This is a personal project; issues and small, focused pull requests are welcome.

## Local setup

```bash
python -m venv .venv && .venv/bin/pip install -e .  # 或 docker compose up --build
```

## Before opening a PR

```bash
.venv/bin/python -m pytest tests -q && .venv/bin/ruff check src tests
```

- Keep changes small and scoped; explain the problem and the fix in the PR description.
- Add or update tests for behavior changes.
- Do not commit secrets, real customer data, or `.env` files. Demo/synthetic data only.
- Security issues: please do not open a public issue with exploit details; use GitHub's private vulnerability reporting if enabled, or contact the maintainer first.
