# intern-alerts

A private, daily internship alert pipeline for internship opportunities. The project follows the architecture in `ARCHITECTURE.md`.

## Local setup

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
cp .env.example .env
python -m internalert --help
```

## Run

```sh
python -m internalert run --dry-run
```

Never commit `.env` or secrets.
