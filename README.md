# NetPulse

A small FastAPI device-monitoring API. It validates IPv4 addresses, tracks routers, switches, and servers, and records an alert when a device changes from online to offline. It supports both in-memory storage and MongoDB document persistence.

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

## MongoDB persistence

The in-memory repository remains the default so isolated development and tests do not require a database. To enable MongoDB:

1. Start a MongoDB server, then copy `.env.example` to `.env`.
2. Set `MONGODB_URI`, `MONGODB_DB_NAME`, `DEVICES_COLLECTION`, `ALERTS_COLLECTION`, and `NETPULSE_REPOSITORY=mongo` in `.env`.
3. Install dependencies with `pip install -r requirements.txt` and start the API with `uvicorn app.main:app --reload`.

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
- **Repository** owns storage details. `InMemoryDeviceRepository` is used by default; `MongoDeviceRepository` implements the same contract with `devices` and `alerts` collections.
- **Events** creates a timestamped offline alert and asks the repository to save it.

The route, service, repository, and event modules form one deployable modular monolith. Both repository implementations satisfy the `DeviceRepository` protocol, so storage can be selected with `NETPULSE_REPOSITORY` without changing service business rules or route contracts.

FastAPI generates `/openapi.json` from route declarations and Pydantic request and response models. Swagger UI at `/docs` renders that schema, including the model examples and documented HTTP responses.
