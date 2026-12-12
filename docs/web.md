# Web front end

A web app for the project, served from the Docker container at <http://localhost:8000>.

- **Your check.** Type any public GitHub repository. The server runs the same health check as `python -m ml.health`: it downloads the repository's last 20 months, builds the study features with the warehouse SQL in a local database, measures how many requests went unanswered, and scores it with Model A and Model B. The result shows the verdict, both risk scores against the flag line, and where the repository sits among the 250 study repositories.
- **The 250 study repositories.** Search and sort every study repository with its label and out of fold Model B score. Click one to place it on the comparison strip. Works without GitHub access.
- **How the models did.** Baseline, Model A and Model B results from the current training run.

Dark theme by default (the slide deck's navy and blue), a light theme toggle, keyboard accessible, works on phones.

## Run it

```bash
echo "GITHUB_TOKEN=<a GitHub token>" >> .env   # once; see below
docker compose build
docker compose up -d web
docker compose ps                                 # web shows "running (healthy)"
open http://localhost:8000
```

Stop it with `docker compose stop web`. Logs: `docker compose logs -f web`.

**The GitHub token is required for live checks.** Without one, GitHub allows 60 requests an hour and a check stops with "GitHub rate limit reached". Any classic or fine grained token with public read access works; with the GitHub CLI installed, `echo "GITHUB_TOKEN=$(gh auth token)" >> .env` writes it. The header shows "Checker ready" when the token is set.

## Put it online (Vercel)

The same app runs as a live website on Vercel's container runtime, using `Dockerfile.vercel`. That image trains
the models while it builds and serves on `$PORT`. Hosted containers keep nothing between requests, so the page runs
each check in one streaming request (`POST /api/check`) instead of starting a job and polling.

1. From the project folder: `npx vercel@latest deploy --prod` (the first run asks you to sign in and name the project).
2. In the Vercel dashboard, open the project, then Settings, Environment Variables, and add `GITHUB_TOKEN` (a token
   with no scopes is enough) for Production. Redeploy once so the container picks it up.
3. Open the URL Vercel prints and check `pydantic/pydantic-settings`.

On the free Hobby plan a request may run for 5 minutes, so the site stops a check at 4 minutes
(`GHPH_CHECK_TIMEOUT=240`). Very busy repositories can need longer; run those with Docker on your laptop.

## How it is built

| Part | Technology |
| --- | --- |
| Front end | React 18, TypeScript, Vite, Tailwind CSS, Radix UI tabs (accessible primitives), Lucide icons, Motion animations |
| Back end | FastAPI on Uvicorn; checks run as background jobs that the page polls every 2 seconds |
| Health check | `ml/health.py` (the same code as the CLI and the pipeline), Node.js PGlite for the warehouse SQL |
| Models | The newest training run in `ml/outputs/`; one is trained automatically (about a second) if none exists |
| Container | Multistage Docker build: Node builds the front end, the Python image serves it; health check on `/api/health` |

API, also browsable at <http://localhost:8000/api/docs>:

| Method and path | What it does |
| --- | --- |
| `POST /api/checks` `{"repository": "owner/repo"}` | Starts a check, returns its id |
| `GET /api/checks/{id}` | Status, latest progress line, and the report when done |
| `GET /api/study` | The 250 study repositories with labels and out of fold scores, plus model results |
| `GET /api/health` | Server status, training run in use, whether a GitHub token is set |

Repository names are validated with the same rule as the CLI before anything runs, at most two checks run at once, and a temporary failure (a GitHub or network hiccup) is retried once. Rate limit and not found errors are reported straight away.

## Design sources

The interface draws on popular open source design repositories that publish prompts and component code:

| Source | What we used |
| --- | --- |
| [awesome-design-skills](https://github.com/bergside/awesome-design-skills) (design prompt files for AI tools) | The **bento** design skill: results as a grid of cards in varied sizes with clear hierarchy |
| [Magic UI](https://github.com/magicuidesign/magicui) (MIT, animated React components) | Animated grid pattern behind the hero, border beam on the check button and live log, number tickers, circular gauges for the model scores, spotlight cards that follow the pointer, and the terminal style live log. Ported from Tailwind 4 to Tailwind 3; each file credits its source. |
| [react-bits](https://github.com/DavidHDev/react-bits) and [shadcn/ui](https://github.com/shadcn-ui/ui) | Component patterns: variant based buttons, badges, accessible primitives |

Animations respect the reduced motion setting; the check's log lists the steps and shows only real progress lines from the server.

## API used by the live site

`POST /api/check` with `{"repository": "owner/repo"}` streams JSON lines: `progress`, `heartbeat`, then one
`result` (the report) or `error`. At most two checks run at once per container.

## Develop

```bash
pip install -r ml/requirements.txt -r web/requirements.txt
python -m uvicorn web.app:app --reload          # API on :8000
cd web/frontend && npm ci && npm run dev         # page on :5173, proxies /api to :8000
python -m unittest web.test_app                  # offline tests, no GitHub needed
```

`web/static/index.html` is a plain fallback page the server uses if the React build is missing.
