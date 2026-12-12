# Tableau Dashboards

This folder contains the interactive Tableau packaged workbook for the GitHub Project Health study.

## Dashboards
- Repository Activity Explorer
- Contributor Dependency & Maintenance Risk
- Development Model Evaluation

## Instructions
Download `GitHub_Project_Health.twbx` and open it using Tableau Desktop. The dashboards read the Supabase warehouse over a live PostgreSQL connection with the read only `ghph_tableau` login; see [Tableau live connection](../docs/tableau_live.md) for the connection steps and the custom SQL in `db/tableau/`.
