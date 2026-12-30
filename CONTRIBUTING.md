# Contributing to AI Council

Thank you for contributing to **AI Council**!

## Developer Certificate of Origin (DCO)

Every commit must include a `Signed-off-by` line certifying that you have the right to submit the contribution under the Apache-2.0 license:

```bash
git commit -s -m "Describe your change"
```

## Development setup

### Backend (Python 3.11+)
```bash
python -m venv .venv
# Windows:
.venv\Scripts\python -m pip install -e . pytest httpx
.venv\Scripts\python -m pytest
# macOS / Linux:
.venv/bin/python -m pip install -e . pytest httpx
.venv/bin/python -m pytest
```

### Frontend (Svelte 5 + TypeScript + Vite)
```bash
cd frontend
npm install
npm run check
npm run build
```

## Ground rules

- **Never commit secrets, API keys, SQLite databases, `data/`, or personal profiles.**
- **Security first:** preserve `DynamicTrustedHostMiddleware`, same-origin checks, `keyring` secret storage, 2-level folder permissions, and shadow-git rollback safety.
- **No vendor lock-in or roles:** all council seats remain equal peers with no hardcoded roles.
- **Respect `characters/CHARACTERS_LICENSE.md`:** keep `frontend/src/hall/bodies.js` working when `characters/` is absent.
