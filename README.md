# Health API

A FastAPI service that receives Apple Health data exported as JSON, writes it to InfluxDB 3, and serves raw metrics and summaries for a health coach or other client. It accepts metrics, nutrition, and workouts from Health Auto Export, and also supports the Workoutdoors workout payload format.

The API stores time-series data in InfluxDB; it does not read Apple Health directly. The summary endpoint combines sleep, recovery, activity, training, energy, fitness, body measurements, and nutrition over a requested period.

## Requirements

- Python 3.12 or newer and [uv](https://docs.astral.sh/uv/).
- An InfluxDB 3 database and a token with access to it.
- An OTLP gRPC endpoint for traces. The endpoint is a required setting even if you do not intend to inspect traces.
- Docker and Docker Compose if you want to run the included infrastructure locally.

## Getting started

1. Install the project dependencies:

   ```sh
   uv sync
   ```

2. Configure the service. Create a `.env` file in the project root and replace the example database and token values:

   ```dotenv
   INFLUXDB_HOST=http://localhost:8181
   INFLUXDB_TOKEN=replace-with-your-token
   INFLUXDB_DATABASE=health
   OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4317
   ```

   Create the database and token in your InfluxDB instance before ingesting data. The API reads these settings from the environment or `.env`.

3. Start the API:

   ```sh
   uv run fastapi dev src/main.py
   ```

   Open [http://localhost:8000/docs](http://localhost:8000/docs) for the interactive API documentation, or [http://localhost:8000/openapi.json](http://localhost:8000/openapi.json) for the OpenAPI schema. Check the API process with `curl http://localhost:8000/readyz` and its database connection with `curl http://localhost:8000/healthz`.

### Local infrastructure

`docker compose up -d` starts InfluxDB 3 Core, InfluxDB Explorer, and Grafana Alloy; it does **not** start the API. InfluxDB is exposed on port 8181, Explorer on 8888, and Alloy's OTLP gRPC receiver is mapped to 4317. The Compose file uses persistent directories under `~/.influxdb` and runs InfluxDB as UID 501 and GID 20, so those directories need appropriate permissions.

Explorer uses `SESSION_SECRET` from the environment or `.env`. Alloy mounts `./scratch/config.alloy`, which is not included in the repository: provide that configuration before starting Alloy, including a receiver listening on the container's port 4317, or configure the API to use another OTLP endpoint. Adjust the Compose setup to your environment before starting it.

## Configuration

Settings are case-insensitive environment variables loaded through Pydantic. Required settings have no default.

| Variable | Default | Purpose |
| --- | --- | --- |
| `INFLUXDB_HOST` | Required | InfluxDB 3 server URL. |
| `INFLUXDB_TOKEN` | Required | Token used for database queries and writes. |
| `INFLUXDB_DATABASE` | Required | Database containing the health measurements. |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | Required | OTLP gRPC trace exporter endpoint. |
| `LOG_LEVEL` | `INFO` | Application log level. |
| `JSON_LOGS` | `true` | Emit structured JSON logs when enabled. |
| `SUMMARY_QUERY_CHUNK_DAYS` | `1` | Number of days per query for chunked daily summary metrics; values below 1 are treated as 1. |
| `ENVIRONMENT` | `homelab` | Deployment environment attached to trace resources. |

`SESSION_SECRET` is consumed by Docker Compose for Explorer, not by the API. Keep `.env`, tokens, exported health data, and database volumes private and out of version control.

## API

All health endpoints use the `/api/v1` prefix. The interactive docs provide the complete request and response schemas.

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/api/v1/health/metrics` | Ingest a Health Auto Export metrics payload. |
| `POST` | `/api/v1/health/nutrition` | Ingest a nutrition metrics payload. |
| `POST` | `/api/v1/health/workouts` | Ingest Health Auto Export or supported Workoutdoors workouts. |
| `GET` | `/api/v1/health/metrics` | List available InfluxDB measurements. |
| `GET` | `/api/v1/health/` | Read measurements over a timestamp range. |
| `GET` | `/api/v1/health/summary` | Build a summary for a reporting period. |
| `POST` | `/api/v1/test` | Append a diagnostic payload to `test_data.json` in the server's working directory. |
| `GET` | `/readyz` | Check that the API process responds. |
| `GET` | `/healthz` | Check the database connection with a SQL query. |

### Ingest data

Configure the exporter to send JSON to the relevant endpoint. For example, a quantity metric can be submitted with:

```sh
curl -X POST http://localhost:8000/api/v1/health/metrics \
  -H 'Content-Type: application/json' \
  -d '{"data":{"metrics":[{"name":"step_count","units":"count","data":[{"source":"Apple Watch","date":"2026-07-15T12:00:00+00:00","qty":1200}]}]}}'
```

A successful response reports the number of metric groups received, for example `{"written":{"metrics":1}}`. Nutrition uses the same metric structure under `data.metrics`; its response uses `nutrition_metrics`. Workouts use `data.workouts`; an empty workout list is rejected. See `/docs` and [the schemas](src/schemas.py) for the full input shapes.

### Read metrics

List measurement names, then supply timezone-aware `from` and `to` timestamps. The range must be ordered and no longer than 30 days. Omit `metrics` to request all available measurements, or provide comma-separated names:

```sh
curl http://localhost:8000/api/v1/health/metrics
curl -G http://localhost:8000/api/v1/health/ \
  --data-urlencode 'from=2026-07-01T00:00:00Z' \
  --data-urlencode 'to=2026-07-08T00:00:00Z' \
  --data-urlencode 'metrics=step_count,active_energy'
```

The response contains a `data` object keyed by measurement name. Unknown names or invalid ranges produce a 400 response.

### Get a summary

```sh
curl -G http://localhost:8000/api/v1/health/summary \
  --data-urlencode 'end_date=2026-07-15' \
  --data-urlencode 'summary_type=week'
```

`end_date` is a date in `YYYY-MM-DD` format. `summary_type` selects one of these inclusive periods:

| Type | Period |
| --- | --- |
| `week` | Seven days ending on `end_date`. |
| `twoweeks` | Fourteen days ending on `end_date`. |
| `thirtydays` | Thirty days ending on `end_date`. |
| `month` | The entire calendar month containing `end_date`, including days after it. |

The response contains period metadata and sections for `recovery`, `sleep`, `sleep_summary`, `training`, `energy`, `fitness`, `body`, and `nutrition`. Missing measurements can produce `null` values; a database failure while building a summary returns 503.

### Sleep reporting

Sleep sessions are assigned to their wake-up date in `Europe/Budapest`, with daylight-saving changes applied. Start and end times are ISO 8601 timestamps with the local UTC offset, for example `2026-03-29T07:30:00+02:00`. Separate sessions on the same date, including naps, remain separate; sessions without both endpoints are excluded. InfluxDB stores the start as UTC and the end as Unix seconds. Offset-free sleep timestamps are interpreted as UTC.

Sleep efficiency is total sleep divided by the exported in-bed duration when both values are valid. Older records lack in-bed duration, so their efficiency is `null` until re-ingested. Summary averages include the available session values.

The sleep query filters on the stored end timestamp and bounds the start time above, but cannot impose a lower start-time bound without excluding arbitrarily long sessions. As sleep history grows it may scan many historical files and hit InfluxDB Core's file limit; a wake-time-indexed measurement and historical backfill would be needed to bound that scan without losing sessions. Other daily summary queries use configurable chunks to reduce the number of files scanned per query.

## Development and deployment

Run the test suite and lint checks with:

```sh
uv run python -m pytest -q
uv run ruff check .
```

Tests use mocked services where appropriate; they do not establish that a live InfluxDB deployment is configured correctly. To run the production-style server locally:

```sh
uv run fastapi run src/main.py --host 0.0.0.0 --port 8000
```

To build and run the API image against services reachable from the container:

```sh
docker build -t health-api .
docker run --rm -p 8000:8000 --env-file .env health-api
```

In a container, `localhost` refers to that container, so set the InfluxDB and OTLP URLs to hosts reachable from it.

Application code is organized by responsibility: `src/routers/` handles HTTP, `src/schemas.py` and `src/summary_schemas.py` define data models, `src/readers/` and `src/writers/` access InfluxDB, and `src/adapters/` normalizes supported external payloads. Runtime settings, logging, middleware, and tracing live in `src/settings.py`, `src/logger.py`, `src/middleware.py`, and `src/telemetry.py`.

## Privacy and observability

The API does not implement authentication. Restrict access at the network or proxy layer before exposing it, especially because it handles health data. The test endpoint persists received payloads to a local file, and validation-failure logs can include a preview of the request body. Protect logs and diagnostic files accordingly.

The service emits structured logs and OpenTelemetry traces, including traces for FastAPI requests and database operations. Trace export uses OTLP over gRPC; configure your collector and retention to suit the sensitivity of the data.
