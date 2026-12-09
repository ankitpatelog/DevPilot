# Contributing

Thank you for contributing to DevPilot.

## Workflow

1. Fork the repository on GitHub.
2. Clone your fork locally.
3. Create a focused branch:

```bash
git checkout -b feature/short-description
```

4. Install dependencies using [SETUP.md](SETUP.md).
5. Make and test your changes.
6. Push the branch and open a pull request against `main`.

## Before opening a pull request

Run the relevant tests:

```bash
python -m pytest -q
```

If you changed the frontend, verify that Streamlit starts and that the
backend health indicator works. If you changed the backend, verify:

```bash
curl http://localhost:8000/health
```

## Guidelines

- Keep changes focused and consistent with the existing architecture.
- Do not commit `.env`, API keys, database files, or workspace contents.
- Add or update tests when behavior changes.
- Explain user-visible changes and testing in the pull request description.
