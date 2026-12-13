# Docker

One command builds the same environment on every teammate's machine: Python 3.12, Node.js 22 and every pinned package. A second container runs a local Postgres 16 warehouse with the same schema as the hosted Supabase project.

| Service | What it is |
|---|---|
| `app` | Training, evaluation, the repository health check and all test suites |
| `warehouse` | Local Postgres 16; on first start it applies every migration in `db/migrations` |

Install Docker Desktop, then run every command from the `GitHub-Project-Health` folder.

## Build

```powershell
docker compose build
```

## Train and evaluate the models

```powershell
docker compose run --rm app python -m ml.train
docker compose run --rm app python -m ml.ab_test
```

Initialize Supabase with [the ML setup](../ml/README.md#train-the-models) first.
Compose passes the loader connection in `.env` to the container. Training reads
the warehouse and publishes model results there; local `.joblib` artifacts and
JSON manifests are mounted under `ml/outputs/<run_id>`.
Results match [the model results](../ml/RESULTS.md): Model A ROC AUC 0.940,
Model B 0.943. For offline regression only, use
`docker compose run --rm app python -m pipeline.run --stages train,abtest --source csv`.
`ml.evaluate` remains the historical verified-handoff ZIP evaluator.

## Check one repository

Put a read only `GITHUB_TOKEN` in your local `.env` first. Compose passes `.env` to the container at run time; it is never copied into the image.

```powershell
docker compose run --rm app python -m ml.health pallets/click --run-dir ml/outputs/<run_id>
```

## Run the tests

```powershell
docker compose run --rm app python -m unittest discover -s test -p "test_*.py"
docker compose run --rm app python -m unittest ml.test_train ml.test_health ml.test_warehouse
docker compose run --rm app sh -c "cd db && npm test"
```

## Local warehouse

```powershell
docker compose up -d warehouse
docker compose exec warehouse psql -U postgres -d ghph -f /verify.sql
```

`verify.sql` should report `t` in every column. The warehouse listens only on this computer, at `localhost:5433` (database `ghph`, user `postgres`, password `local-only` unless you set `LOCAL_WAREHOUSE_PASSWORD`). It holds the schema, not the collected data; the hosted Supabase project stays the shared source of truth.

To rebuild the warehouse from scratch, which reapplies every migration:

```powershell
docker compose down -v
docker compose up -d warehouse
```

## Notes

1. `.dockerignore` keeps `.env`, raw data, virtual environments and model outputs out of the image.
2. The container runs as an unprivileged user.
3. `.gitattributes` keeps `.sh` files with Linux line endings, so the warehouse setup script works from a Windows checkout.
