# NetPulse frontend

React + TypeScript + Vite dashboard for the FastAPI backend in the repository root.

```bash
npm install
cp .env.example .env
npm run dev
```

Set `VITE_API_BASE_URL` in `.env` to the backend origin when it is not `http://localhost:8000`. The app uses the device, alert, and health endpoints. Run `npm run lint` and `npm run build` before submitting frontend changes.
