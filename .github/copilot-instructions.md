# Project Architecture & Coding Standards

## Stack and layout
- Backend: FastAPI at the repository root in `app/`; API runs at `http://localhost:8000`.
- Frontend: React + TypeScript + Vite in `frontend/`; dev server runs at `http://localhost:5173`.
- The backend's Pydantic API schemas are in `app/models.py`, and routes are in `app/routes/`.
- The service depends on the `DeviceRepository` contract; in-memory, MongoDB, and MySQL implementations must preserve its behavior.

## Frontend conventions
- Keep all HTTP calls in `frontend/src/api/` and use `import.meta.env.VITE_API_BASE_URL`.
- Match API payloads to the Pydantic schemas in `app/models.py`; keep shared frontend types in `frontend/src/api/types.ts`.
- Use functional React components and hooks, with explicit loading and error states for API calls.
- Never hardcode the backend URL in UI components. Document frontend environment variables in `frontend/.env.example`; do not commit `.env` files.
- Preserve accessible labels, keyboard focus, and responsive layouts when changing UI.

## Validation
- Backend tests: `python -m pytest -q` from the repository root.
- Frontend lint/build: `npm run lint` and `npm run build` from `frontend/`.
- For SQL schema changes, add or update Alembic revisions and check `alembic upgrade head --sql`.
