# Demo runbook

A three minute live demo for the class presentation: the Tableau dashboard, then the health check command on two repositories. Everything below runs from the `GitHub-Project-Health` folder in PowerShell on the presenting laptop. Every step has a backup, so the demo works even with no internet.

## The day before

1. **Wake the database.** The Supabase free plan pauses a project after about a week without activity. Open the Supabase dashboard, choose the `github-project-health` project, open the SQL Editor and run:

   ```sql
   select count(*) from ghph.study_features;
   ```

   Expect **250** for the current study. If the project is paused, restore it. Both training and the live Tableau Desktop workbook need Supabase; the single-repository health command can use its saved model artifacts without a hosted connection.

2. **Set up the laptop once.** Follow [Install the Python packages](../ml/README.md#install-the-python-packages) and steps 2 and 3 of [Set up once](../ml/REPO_HEALTH.md#set-up-once): Node.js 22, `npm.cmd ci` in `db`, and a read only `GITHUB_TOKEN` in your local `.env`. A token avoids GitHub's rate limit for anonymous requests, which a single busy repository can use up.

3. **Train once and note the run folder.**

   ```powershell
   .\ml\.venv\Scripts\python.exe -m ml.train
   ```

   Training prints `Saved ML run to ...\ml\outputs\<run_id>`. In `run_manifest.json`, check `development_diagnostics_at_threshold`: for the original study dataset, Model A shows ROC AUC 0.940 and Model B 0.943. The same results are stored in Supabase's `ghph.model_dev_results` for that run ID.

4. **Choose two repositories and rehearse.** You want one whose first line ends in `Below the maintenance-neglect threshold` and one that ends in `Maintenance neglect observed`. The command looks at the eight months before the current month, so a repository's status today can differ from the study period. Run each candidate and keep the first two that give a clear result:

   ```powershell
   .\ml\.venv\Scripts\python.exe -m ml.health pallets/click --run-dir .\ml\outputs\<run_id>
   .\ml\.venv\Scripts\python.exe -m ml.health YaoFANGUK/video-subtitle-remover --run-dir .\ml\outputs\<run_id>
   .\ml\.venv\Scripts\python.exe -m ml.health Mikubill/sd-webui-controlnet --run-dir .\ml\outputs\<run_id>
   ```

   `pallets/click` is a likely healthy candidate. The other two were positive in the study at the November 2024 cutoff; check whether they still are. Time each run: pick repositories that finish in under a minute.

   Things you may see, and what they mean:

   | Output | Meaning |
   |---|---|
   | This repository contributed to model training at an earlier date. | Expected for repositories from the study. The score still shows. |
   | Model score unavailable, with a stars or archive reason | The repository is outside the model's scope (200 to 20,000 stars, not archived). The health status line still works; say so and move on. |
   | Insufficient evidence | Fewer than 5 requests qualified. Choose another repository. |

5. **Make the backups.** For each chosen repository save the JSON and take a screenshot of the terminal output:

   ```powershell
   .\ml\.venv\Scripts\python.exe -m ml.health OWNER/REPO --run-dir .\ml\outputs\<run_id> --json > .\ml\outputs\demo_OWNER_REPO.json
   ```

   Ask Nicole for a PDF or image export of each dashboard page. Put the screenshots and PDF in one folder on the desktop.

## On the day

1. Open the Tableau link, the terminal (already in the project folder, with the commands typed into history) and the backup folder before the presentation starts.
2. Close other apps that send notifications.

## Demo script

| Step | Do | Say |
|---|---|---|
| 1 | Open the Tableau dashboard. Show the pages Nicole prepared. | “This is every repository in our study, with its activity, its outcome and each model’s score.” |
| 2 | Run the health check on the healthy repository. Point at the first line. | “Anyone can check a public repository by name. This one answered its requests: it’s below the neglect threshold.” |
| 3 | Point at the observed window and the counts. | “It looked at the last eight months and counted how many requests got no human reply within 30 days and were still open at day 90.” |
| 4 | Run it on the neglected repository. | “Here most requests were left waiting, so neglect is observed.” |
| 5 | Point at the model scores. | “The scores rank how likely the model thinks neglect is. They are development results, not calibrated probabilities.” |

## If something breaks

| Symptom | Fix |
|---|---|
| `GitHub rate limit reached` or HTTP 403 | Check `GITHUB_TOKEN` in `.env`. During the presentation, switch to the saved screenshot. |
| `Could not start the local database` | Run `npm.cmd ci` in `db` and check `node --version` shows 22. |
| `could not load psycopg` | Rerun the install command in [the ML guide](../ml/README.md#install-the-python-packages) with the same `ml\.venv` Python. |
| A run takes more than a minute | Stop it with Ctrl+C and show the saved screenshot. Use only rehearsed repositories. |
| No internet | Use the dashboard PDF and the screenshots for every step. |
