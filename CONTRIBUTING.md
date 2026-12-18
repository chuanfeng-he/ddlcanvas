# Contributing to `ddlcanvas`

Thank you for your interest in contributing to `ddlcanvas`!

## Development Setup

```bash
git clone https://github.com/chuanfeng-he/ddlcanvas.git
cd ddlcanvas
python -m pip install -e ".[dev]"
```

## Quality Gates

Every pull request must pass all three checks with zero warnings or errors across Linux, macOS, and Windows:

```bash
ruff check src tests
mypy --strict --python-version 3.10 -p ddlcanvas
pytest -v
```

## Design Guidelines

1. **Zero Runtime Dependencies**: Do not add third-party runtime packages; use Python 3.10+ standard library modules only.
2. **Windows File Handle Safety**: Always explicitly `.close()` any `sqlite3.Connection` in tests and library code before temporary directories are cleaned up.
3. **Deterministic Output**: Keep Sugiyama SVG layout coordinates and `seed_synth` outputs 100% deterministic for identical inputs and seeds.
