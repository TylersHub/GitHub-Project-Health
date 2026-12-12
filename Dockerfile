# GitHub Project Health: one reproducible environment for training,
# evaluation, the repository health check and the test suites.
#
#   docker compose build
#   docker compose run --rm app python -m ml.train
#   docker compose up -d web          # web front end at http://localhost:8000
#
# See docs/docker.md for every command.

FROM node:22-bookworm-slim AS node

# Build the React web front end (web/frontend) into static files.
FROM node:22-bookworm-slim AS frontend
WORKDIR /frontend
COPY web/frontend/package.json web/frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/frontend/ ./
RUN npm run build

FROM python:3.12-slim-bookworm

# Node.js 22 runs the local PGlite database used by ml.health and db tests.
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependencies first, so code changes do not reinstall packages.
# ml/requirements.txt also pulls in test/requirements.txt (requests, python-dotenv, psycopg).
# matplotlib is the one extra package ml.evaluate needs; it works with the training SciPy pin.
COPY ml/requirements.txt ml/requirements.txt
COPY test/requirements.txt test/requirements.txt
COPY web/requirements.txt web/requirements.txt
RUN pip install -r ml/requirements.txt -r web/requirements.txt matplotlib==3.10.6

COPY db/package.json db/package-lock.json db/
RUN cd db && npm ci --ignore-scripts --no-audit --no-fund

COPY . .
COPY --from=frontend /frontend/dist web/frontend/dist

# Run as an unprivileged user.
RUN useradd --create-home --uid 1000 app \
    && mkdir -p ml/outputs pipeline/runs \
    && chown -R app:app ml/outputs pipeline/runs
USER app

CMD ["python", "-m", "ml.train"]
