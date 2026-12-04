# NetPulse

A full-stack device-monitoring application. The FastAPI backend validates IPv4 addresses, tracks routers, switches, and servers, and records alerts on online-to-offline transitions. The React + Vite frontend is in `frontend/`. The backend supports in-memory, MongoDB, and MySQL storage.

## Run

From the project root, create and activate a virtual environment, then install the requirements:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open `/docs` for interactive API documentation. The API exposes:

- `POST /devices`
- `GET /devices`
- `GET /devices/{device_id}`
- `PATCH /devices/{device_id}/status`
- `GET /alerts`
- `GET /health`

Device registration requires a string `device_id`, `name`, `device_type` (`router`, `switch`, or `server`), and a valid IPv4 `ip_address`. Status defaults to `online`.

## MySQL persistence and Alembic migrations

The in-memory repository remains the default for isolated development and tests. To use MySQL:

1. Start MySQL and create the target database; `.env.example` contains development settings to copy into `.env`.
2. Set `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_DB`, `MYSQL_USER`, `MYSQL_PASSWORD`, and optionally `DATABASE_URL` (a `mysql+pymysql` URL). Set `NETPULSE_REPOSITORY=mysql`.
3. Install dependencies with `pip install -r requirements.txt`.
4. Apply the checked-in schema revisions and start the API:

```bash
alembic upgrade head
alembic current
uvicorn app.main:app --reload
```

`alembic/versions/0001_create_devices_and_alerts.py` creates the devices and alerts tables. `0002_add_device_location.py` adds the optional device location column. `0003_add_saga_workflows.py` adds the isolated Saga, target-provisioning, outbox, idempotency, and dead-letter tables. To create a migration after changing the ORM schema, run `alembic revision --autogenerate -m "describe the schema change"`, review the generated migration, then use `alembic upgrade head`. `alembic downgrade -1` reverts the latest revision; follow with `alembic upgrade head` to reapply it.

The MySQL repository uses one SQLAlchemy session per API request, commits writes, rolls back failed writes, maps duplicate device IDs to the service's domain error, and returns Pydantic models rather than ORM objects. The MySQL server and database must be available before running migrations or serving requests with the MySQL backend.

## Distributed Saga workflows

The `app/sagas/` package is a standalone architecture lab; it does not change the existing REST routes. `TargetOnboardingSaga` runs `register_node`, `assign_probe_slot`, and `enable_alert_rule` in separate SQLAlchemy transactions. Its Saga-owned targets live in `saga_targets`, not the public `devices` table, so the intermediate `PROVISIONING` and compensation `DEPROVISIONED` states do not leak into the existing API's `online`/`offline` contract.

Each successful step stores its idempotency result, step log, and domain outbox event in the same transaction as its business change. Step logs and structured application logs carry the Saga's correlation ID. Forward failures trigger LIFO semantic compensations. Compensation retries use bounded exponential backoff; after the configured attempts, the Saga is placed in `COMPENSATION_FAILED`, a dead-letter record is saved, and a high-priority `SagaInterventionRequired` event is written to the outbox. Call `TargetOnboardingSaga.resume_failed_compensation(saga_id)` after repairing the dependency to continue from the failed compensation.

After provisioning MySQL and applying migrations, a Saga can be started from Python:

```python
from app.db.session import SessionLocal
from app.models import DeviceCreate
from app.sagas.orchestrator import TargetOnboardingSaga

saga = TargetOnboardingSaga(SessionLocal)
execution = saga.execute(
    DeviceCreate(
        device_id="RTR-SAGA-01",
        name="Saga Router",
        device_type="router",
        ip_address="192.168.10.20",
    )
)
print(execution.saga_id, execution.status)
```

`app/sagas/choreography.py` demonstrates a broker-swappable in-process event bus for offline incidents and notification escalation, including correlation/causation IDs, retry exhaustion, compensation, and duplicate event handling. It is an executable example, not a configured Kafka/RabbitMQ publisher. The transactional outbox is persisted for a separate publisher/worker to deliver; this lab does not start a background publisher.

Run the Saga tests with SQLite temporary databases:

```bash
python -m pytest tests/sagas/test_onboarding_saga.py -v
python -m pytest tests/sagas/test_idempotency.py -v
python -m pytest tests/sagas/test_choreography.py -v
```

## MongoDB persistence

To select MongoDB instead:

1. Start a MongoDB server, then copy `.env.example` to `.env`.
2. Set `MONGODB_URI`, `MONGODB_DB_NAME`, `DEVICES_COLLECTION`, `ALERTS_COLLECTION`, and `NETPULSE_REPOSITORY=mongo` in `.env`.
3. Start the API with `uvicorn app.main:app --reload`.

When MongoDB mode starts, the app creates a unique index on `devices.device_id` and lookup indexes on `alerts.device_id` and `alerts.timestamp`. The client is closed during application shutdown. Existing device documents without the optional `location` field remain readable; their API representation uses `location: null`.

Run the index setup and inspect the collections/indexes with:

```bash
python -c "from app.db.mongo import get_db; from app.db.collections import ensure_indexes; db = get_db(); ensure_indexes(db); print(db.list_collection_names(), db.devices.index_information())"
```

MongoDB must be reachable for this command and when starting the API in MongoDB mode.

Run the automated tests with:

```bash
python -m pytest -q
```

## React frontend

The frontend lives beside the backend in `frontend/`:

```bash
cd frontend
npm install
cp .env.example .env
npm run dev
```

Set `VITE_API_BASE_URL` in `frontend/.env` if the FastAPI server is not at `http://localhost:8000`. Start the backend separately from the repository root with `uvicorn app.main:app --reload`; CORS allows the Vite origins `http://localhost:5173` and `http://127.0.0.1:5173`. Run `npm run build` in `frontend/` to type-check and create the production bundle. The dashboard reads health, devices, and alerts; it supports device registration and status changes.

## Verify the offline alert in Swagger

Device and alert data are held in memory and reset when the application process restarts. Restart the server for a clean walkthrough, then open `/docs` and run these requests in order:

1. In `POST /devices`, select **Try it out**, paste the JSON below, and select **Execute**. Expect HTTP 201.

```json
{
  "device_id": "RTR-101",
  "name": "Branch Router",
  "device_type": "router",
  "ip_address": "192.168.10.1",
  "status": "online"
}
```

2. In `PATCH /devices/{device_id}/status`, enter `RTR-101` as the device ID. Paste the body below and select **Execute**. Expect HTTP 200 and `offline` in the response.

```json
{
  "status": "offline"
}
```

3. Run `GET /alerts`. It should contain exactly one alert for `RTR-101`. Repeat the same PATCH, then run `GET /alerts` again; there is still only one alert. Registering `RTR-101` again returns HTTP 409. If it already exists, restart the server or use a new ID such as `RTR-102`.

## Architecture

- **Routes** define the REST endpoints and translate service errors into HTTP responses.
- **Service** enforces the device rules and detects online-to-offline transitions without depending on HTTP.
- **Repository** owns storage details. `InMemoryDeviceRepository` is used by default; `MongoDeviceRepository` persists documents, while `MySqlDeviceRepository` uses SQLAlchemy records and Alembic-managed tables.
- **Events** creates a timestamped offline alert and asks the repository to save it.

The route, service, repository, and event modules form one deployable modular monolith. The repository implementations share the `DeviceRepository` contract, so storage can be selected with `NETPULSE_REPOSITORY` without changing service business rules or route contracts. Alembic revisions describe and evolve the relational schema separately from the Pydantic API models.

FastAPI generates `/openapi.json` from route declarations and Pydantic request and response models. Swagger UI at `/docs` renders that schema, including the model examples and documented HTTP responses.
