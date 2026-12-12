# Final demo: recording checklist

Everything below was tested on December 11, 2026: 123 automated tests pass (71 collection, 33 model, pipeline and web, 19 database), retraining reproduces the reported results (ROC AUC 0.940 and 0.943, bootstrap interval [−0.046, +0.048]), and a live health check of `pydantic/pydantic-settings` ran in Docker on December 9 (25 seconds, below the neglect threshold, scores 0.013 and 0.020).

## Before you record (about 10 minutes, once)

1. **Get the code.** In the project folder, on the branch with the web front end: `git status` shows a clean tree.
2. **Add the GitHub token. Required.** Without it a live check stops after about 25 seconds with "GitHub rate limit reached".
   ```bash
   echo "GITHUB_TOKEN=<your token>" >> .env        # or: echo "GITHUB_TOKEN=$(gh auth token)" >> .env
   ```
3. **Open Docker Desktop**, then build and start the containers:
   ```bash
   docker compose build                             # 1 to 3 minutes the first time
   docker compose up -d warehouse web
   docker compose ps                                # both show "running (healthy)"
   ```
4. **Open <http://localhost:8000>.** The header must say "Checker ready". If it says "no GitHub token set", fix step 2 and run `docker compose up -d web` again.
5. **Do one warm up check** with `pydantic/pydantic-settings`, so you know how long it takes on your network.
6. **Tableau.** Open `tableau/GitHub_Project_Health.twbx`. If it asks for the Postgres password, sign in (Session pooler, Require SSL) and refresh the extract, or press Cancel to use the packaged data. Check all three dashboards open.
7. **Screen.** Turn on Do Not Disturb, close other tabs, set the browser zoom to 110%, and make the terminal font large.

## Run sheet (7:00)

| Time | Who | Segment | On screen |
| --- | --- | --- | --- |
| 0:00 | Zihad | Question and architecture | `docs/diagrams.md`: GitHub API → Python ETL → Supabase Postgres → SQL features → scikit-learn → Tableau and web |
| 0:30 | Hurera | Extract and load | `test/github_pipeline.py` collecting and loading, fast forwarded with timestamps; `ingest_queue` going from todo to done |
| 1:50 | Furkan | Transform | `build_study_features`, `build_maintenance_outcomes`, `v_maintenance_training`; bots removed, 70% neglect label, 250 repos |
| 2:40 | Tyler | Models | `ml/train.py`: baseline, Model A, Model B, scikit-learn logistic regression, 4 folds split by repository |
| 3:40 | Tasfia | Evaluation | Accuracy trap (baseline 98%, catches nothing), recall 3 of 4, ROC AUC 0.94, A/B test shows no significant difference |
| 4:30 | Nicole | Tableau | Data Source tab first (connection and refresh), then the three dashboards |
| 6:00 | Zihad | Extra credit | See below, about 45 seconds |
| 6:45 | Zihad | Conclusion | Watch who answers, not who codes; limits: 4 positive cases, development results only |

### Extra credit segment (show each one working)

1. **Docker.** Terminal: `docker compose ps` shows `web` and `warehouse` running and healthy.
2. **Modern web front end.** Browser at localhost:8000: type a repository not in the study, start the check, fast forward the wait, show the verdict, both risk scores against the flag line, and the dot on the 250 repository strip. Click "The 250 study repositories", search one, then toggle dark mode.
3. **Automated pipeline.** `docker compose run --rm app python -m pipeline.run --stages tests,train,abtest`, fast forwarded: all tests pass, models retrain, A/B result prints.
4. **Database in 2NF.** `docs/normalization.md`: the key and dependency table.
5. **Cloud.** The hosted Supabase project, and the GitHub Actions run page once the branch is merged.

Say what each is in one line; do not read the docs aloud.

## If something goes wrong while recording

| What you see | What to do |
| --- | --- |
| "GitHub rate limit reached" | The token is missing or used up. Add it to `.env`, run `docker compose up -d web`, check again. |
| A check runs past 5 minutes | Busy repositories take longer. Fast forward, or use `pydantic/pydantic-settings` or `pytest-dev/pytest-xdist`. |
| "No model score: outside model scope" | Not an error: the models only score Python repos with 200 to 20,000 stars and 30+ commits in the last year. The health verdict still shows. |
| Page does not load | `docker compose ps`; if `web` is not healthy, `docker compose logs web`. Port 8000 busy: stop the other program or `docker compose down` then `up -d web`. |
| Tableau sign in fails | Check the JDBC driver is in `~/Library/Tableau/Drivers`, use the Session pooler address, tick Require SSL. Or press Cancel and present the packaged data. |

## Do not claim

- AI integration or WebSockets: not built.
- That Tableau is fully live: five of six sources are packaged files; only Monthly Repository Activity comes from Postgres.
- That the models are proven on new repositories: scores rank risk and are untested outside the study.
