# Check one GitHub repository

Run this from the `GitHub-Project-Health` folder. Replace `pallets/itsdangerous` with the repository you want to check. A full `https://github.com/OWNER/REPO` URL also works.

```powershell
.\ml\.venv\Scripts\python.exe -m ml.health https://github.com/OWNER/REPO
```

To use GraphQL requests:

.\ml\.venv\Scripts\python.exe -m ml.health OWNER/REPO --transport graphql

To use REST requests:

.\ml\.venv\Scripts\python.exe -m ml.health OWNER/REPO --transport rest

## Set up once

1. [Set up Python 3.11 and the ML virtual environment](README.md#install-the-python-packages). If you already created it, rerun the install command below to add the GitHub and database dependencies, including `psycopg`.

   ```powershell
   .\ml\.venv\Scripts\python.exe -m pip install -r .\ml\requirements.txt
   ```

2. Install Node.js 22 and run these commands from the project folder. The command uses an embedded local database for the existing SQL feature calculations. It starts and stops the database automatically. Supabase credentials are unnecessary.

   ```powershell
   Push-Location .\db
   npm.cmd ci
   Pop-Location
   ```

3. Try the command without a token on a small public repo. For a busy repo or if GitHub reports a rate limit, add `GITHUB_TOKEN` to your local `.env` using `.env.example` as a reference. A read-only token also enables batched review collection. For a private repo you have permission to read, use a token with read access to its metadata, contents, issues, and pull requests, and add `--allow-private`. The command displays activity metrics for private repositories. Model scores are available only for repositories that fit the public study sample.

With a token, `ml.health` uses GraphQL for repository details, default-branch commits, and batched PR reviews. REST supplies the repository-wide backlog and comments. Without a token, it uses the public REST endpoints. Use `--transport rest` to use REST throughout or `--transport graphql` to require a token and select the GraphQL-enabled path. JSON reports the path as `github_transport`.

## Read the report

The first line shows the repository's **observed maintenance health**. It uses the eight months ending at the cutoff and counts human-opened issues and pull requests that had time for 90 days of follow-up. A request counts as neglected when it received no response from another human within 30 days and was still open and unmerged at day 90.

| Health status                               | What it means                                                        |
| ------------------------------------------- | -------------------------------------------------------------------- |
| **Maintenance neglect observed**            | At least five requests qualified, and at least 70% were neglected.   |
| **Below the maintenance-neglect threshold** | At least five requests qualified, and fewer than 70% were neglected. |
| **Insufficient evidence**                   | Too few requests qualified or the necessary history was unavailable. |

The terminal shows the observation dates and the counts behind the status. JSON includes these in `health`. The 70% rule matches the ML export. The observed status uses completed follow-up and is available independently of the optional model scores.

The cutoff defaults to the start of the current month in UTC. When 12 months of history are available, the report also shows human commit counts, contributor concentration, and issue and PR activity from that period. Historical open status is approximate because GitHub may have reopened items since the cutoff.

Use `--cutoff 2024-11-01` to choose a historical month boundary. Use `--json` to get all features and the report status in a machine-readable format. Progress and errors go to the terminal's error stream, so you can save the JSON independently.

```powershell
.\ml\.venv\Scripts\python.exe -m ml.health https://github.com/OWNER/REPO --json > repo-health.json
```

## Optional model scores

[Train the models](README.md#train-the-models), then replace `YOUR_RUN_ID` with the folder name printed by the trainer:

```powershell
.\ml\.venv\Scripts\python.exe -m ml.health https://github.com/OWNER/REPO --run-dir .\ml\outputs\YOUR_RUN_ID
```

The command prints Model A and Model B scores when the repository passes the feature-side study checks. These include a full 12-month history, a public non-fork Python repository, the study's 200–20,000 star range, and at least 30 human non-merge commits. The training study also required five future requests to establish a label. A pre-cutoff check cannot verify that requirement. For repos already in the training run at the same cutoff, look for an original-cohort score in `ghph.model_dev_scores` using the run and repository IDs (`predictions.csv` for offline runs only).

A higher score means the model ranks the repository as more likely to meet the specific neglect rule. A score of at least `0.50` triggers a prototype flag. These scores are exploratory, including at recent cutoffs. Independent evaluation is still pending. Use the activity metrics to understand what the report observed. See [the model results](RESULTS.md) for the development comparison.

Run the command's tests with `.\ml\.venv\Scripts\python.exe -m unittest -v ml.test_health` after completing setup.
