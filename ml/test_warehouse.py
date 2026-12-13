"""Database-backed training and Tableau integration, using local PostgreSQL."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import xml.etree.ElementTree as ET
import zipfile

import pandas as pd

from ml import train, warehouse
from ml.health import local_database
from tableau.make_live import QUERIES, convert, query_types, validate


class WarehouseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.database = local_database()
        cls.db = cls.database.__enter__()
        cls.addClassCleanup(cls.database.__exit__, None, None, None)
        cls.rows = train.read_table(train.DATA_DIR / "ghph_cleaned.csv").reset_index().astype(object)
        cls.audit = train.read_table(train.DATA_DIR / "ghph_outcome_audit.csv").reset_index().astype(object)
        cls.rows = cls.rows.where(pd.notna(cls.rows), None).to_dict("records")
        cls.audit = cls.audit.where(pd.notna(cls.audit), None).to_dict("records")
        cls.manifest = json.loads((train.DATA_DIR / "cleaning_manifest.json").read_text(encoding="utf-8"))
        with cls.db.cursor() as cursor:
            cursor.executemany("""
                insert into ghph.repos(repo_id,full_name,owner_login,created_at,history_from,snapshot_at)
                values (%s,%s,'fixture','2020-01-01Z','2023-11-01','2026-01-01Z')
            """, [(row["repo_id"], row["full_name"]) for row in cls.rows])
        cls.dataset_id = warehouse.publish_dataset(cls.rows, cls.audit, cls.manifest, cls.db)
        cls.db.commit()

    def tearDown(self):
        self.db.rollback()

    def test_round_trip_preserves_features_labels_nulls_and_cohorts(self):
        features, target, cohort, dataset_id = warehouse.load_dataset(self.dataset_id, self.db)
        expected = train.load_export(train.DATA_DIR)
        for actual, reference in zip((features, target, cohort), expected):
            if isinstance(actual, pd.DataFrame):
                pd.testing.assert_frame_equal(actual, reference)
            else:
                pd.testing.assert_series_equal(actual, reference)
        self.assertEqual(dataset_id, self.dataset_id)
        repeated = warehouse.publish_dataset(
            self.rows[::-1], self.audit, {**self.manifest, "generated_at": "different"}, self.db)
        self.assertEqual(repeated, dataset_id)
        self.assertEqual(self.db.execute("select count(*) from ghph.cleaned_datasets").fetchone()[0], 1)
        with self.assertRaisesRegex(ValueError, "No matching"):
            warehouse.load_dataset("missing", self.db)

    def test_bad_import_does_not_replace_latest_valid_dataset(self):
        audit = [dict(row) for row in self.audit]
        audit[0]["neglected_rate"] += .25
        with self.assertRaisesRegex(ValueError, "content hash"):
            warehouse.publish_dataset(self.rows, audit, self.manifest, self.db)
        self.assertEqual(self.db.execute("select count(*) from ghph.cleaned_datasets").fetchone()[0], 1)
        self.assertEqual(warehouse.load_dataset(connection=self.db)[-1], self.dataset_id)

    def test_monthly_response_includes_reviews_and_distinguishes_uncollected_months(self):
        rid = self.rows[0]["repo_id"]
        self.db.execute("""
            insert into ghph.model_dev_runs(run_id,t0,feature_window_months,label_window_months,
                target_definition,prediction_type,dataset_id)
            values ('monthly','2024-11-01',12,8,%s,'development_oof',%s)
        """, (train.TARGET_VERSION, self.dataset_id))
        people = [self.db.execute("""
            insert into ghph.authors(author_key,github_user_id,is_human) values (%s,%s,true) returning author_id
        """, (f"gh:{uid}", uid)).fetchone()[0] for uid in (1, 2)]
        self.db.execute("""
            insert into ghph.issues(repo_id,number,is_pr,author_id,state,created_at)
            values (%s,1,true,%s,'open','2024-09-10 00:00Z')
        """, (rid, people[0]))
        self.db.execute("""
            insert into ghph.pr_reviews(repo_id,review_id,pr_number,reviewer_id,state,submitted_at)
            values (%s,1,1,%s,'COMMENTED','2024-09-10 01:00Z'),(%s,2,1,%s,'APPROVED','2024-09-10 06:00Z')
        """, (rid, people[0], rid, people[1]))
        self.db.execute("""
            insert into ghph.ingest_log(repo_id,endpoint,status,coverage_from,coverage_until,pagination_complete)
            select %s,e,'ok','2024-09-01Z','2024-10-01Z',true from unnest(array['issues','comments','reviews']) e
        """, (rid,))
        query = (warehouse.ROOT / "db" / "tableau" / "monthly_rollups.sql").read_text(encoding="utf-8")
        self.assertEqual(self.db.execute(f"""
            select issues_closed,prs_merged,median_first_response_hrs from ({query}) q
            where repo_id=%s and month in ('2024-09-01','2024-10-01') order by month
        """, (rid,)).fetchall(), [(0, 0, 6), (None, None, None)])

    def test_changed_snapshot_is_rejected_and_loader_cannot_mutate_it(self):
        with self.db.transaction(force_rollback=True):
            self.db.execute("""
                update ghph.cleaned_repositories set metrics=jsonb_set(metrics,'{repo_age_days}','999')
                where dataset_id=%s and repo_id=%s
            """, (self.dataset_id, self.rows[0]["repo_id"]))
            with self.assertRaisesRegex(ValueError, "content hash"):
                warehouse.load_dataset(self.dataset_id, self.db)
        permissions = self.db.execute("""
            select has_table_privilege('ghph_loader','ghph.cleaned_repositories','INSERT'),
                   has_table_privilege('ghph_loader','ghph.cleaned_repositories','UPDATE'),
                   has_table_privilege('ghph_tableau','ghph.cleaned_repositories','SELECT'),
                   has_table_privilege('ghph_tableau','ghph.cleaned_repositories','INSERT')
        """).fetchone()
        self.assertEqual(permissions, (True, False, True, False))
        with self.db.transaction(force_rollback=True):
            self.db.execute("set local role ghph_loader")
            self.assertEqual(len(warehouse.load_dataset(self.dataset_id, self.db)[0]), 250)
            self.assertEqual(warehouse.publish_dataset(self.rows, self.audit, self.manifest, self.db),
                             self.dataset_id)
        with self.db.transaction(force_rollback=True):
            self.db.execute("set local role ghph_tableau")
            self.assertEqual(self.db.execute("select count(*) from ghph.v_cleaned_training").fetchone()[0], 250)
        rls = self.db.execute("""
            select bool_and(relrowsecurity) from pg_class c join pg_namespace n on n.oid=c.relnamespace
            where n.nspname='ghph' and c.relname in
                ('cleaned_datasets','cleaned_repositories','health_reports',
                 'model_dev_runs','model_dev_folds','model_dev_results','model_dev_scores')
        """).fetchone()[0]
        self.assertTrue(rls)

    def test_training_publishes_results_without_reading_or_writing_csv(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(
            train, "load_export", side_effect=AssertionError("CSV training input used")
        ):
            result = train.run_training(None, Path(folder), dataset_id=self.dataset_id, connection=self.db)
            self.assertEqual(list(result.glob("*.csv")), [])
            manifest = json.loads((result / "run_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["dataset_id"], self.dataset_id)
            self.assertEqual(len(train.development_ids(result)), 250)
            predictions, labels, run_id, dataset_id = warehouse.load_run(result.name, self.db)
            self.assertEqual((run_id, dataset_id), (result.name, self.dataset_id))
            self.assertEqual(len(predictions), 600)
            self.assertEqual(int(labels.sum()), 54)
            scores = predictions.pivot(index="repo_id", columns="model_id", values="score_class_1")
            self.assertEqual(int(labels.loc[scores.index].sum()), 4)
            for model in ("model_a", "model_b"):
                self.assertAlmostEqual(manifest["development_diagnostics_at_threshold"][model]["accuracy"], .915)
            self.assertEqual(self.db.execute(
                "select count(*) from ghph.model_dev_folds where run_id=%s", (run_id,)
            ).fetchone()[0], 200)
            warehouse.publish_health("test", [{
                "repo_id": 999999999, "repository": "fixture/new", "cutoff": "2026-12-01",
                "health": {"status": "below_neglect_threshold"},
                "metrics": {"bf80": None, "days_since_last_commit": 2,
                            "issue_no_response_30d_fraction": .1},
                "model": {"run_id": run_id, "scores": {"model_b": {"score": .2}}},
            }], self.db)
            for path in (warehouse.ROOT / "db" / "tableau").glob("*.sql"):
                with self.subTest(query=path.name):
                    rows = self.db.execute(path.read_text(encoding="utf-8")).fetchall()
                    expected = {"repositories.sql": 250, "model_scores.sql": 600,
                                "model_results.sql": 3, "disagreements.sql": 6,
                                "monthly.sql": 5000, "monthly_commits.sql": 3000,
                                "monthly_rollups.sql": 5000, "health_compare.sql": 251}
                    self.assertEqual(len(rows), expected[path.name])
            # A failed publication must not expose a partial "latest" run.
            broken = {**manifest, "run_id": "broken"}
            with self.assertRaisesRegex(RuntimeError, "Warehouse operation failed"):
                warehouse.publish_run(broken, pd.DataFrame({"scoring_fold": [1]}, index=[-1]),
                                      predictions, self.db)
            self.assertEqual(self.db.execute(
                "select count(*) from ghph.model_dev_runs where run_id='broken'"
            ).fetchone()[0], 0)


class WorkbookTests(unittest.TestCase):
    def test_conversion_keeps_fields_and_relationships_but_removes_packaged_data(self):
        source = warehouse.ROOT / "tableau" / "GitHub_Project_Health.twbx"
        with zipfile.ZipFile(source) as archive:
            before = ET.fromstring(archive.read("GitHub_Project_Health.twb"))
        with tempfile.TemporaryDirectory() as folder:
            monthly = before.find("./datasources/datasource[@caption='Monthly Repository Activity']/object-graph/objects/object")
            properties = ET.SubElement(monthly, "properties", context="extract")
            ET.SubElement(properties, "relation", table="[Extract].[old_months]", type="table")
            fixture = Path(folder) / "old.twbx"
            with zipfile.ZipFile(fixture, "w") as archive:
                archive.writestr("GitHub_Project_Health.twb", ET.tostring(before))
                archive.writestr("Data/old.hyper", b"fixture")
            output = Path(folder) / "live.twbx"
            with local_database() as db:
                types = query_types(db)
                convert(fixture, output, db)
            with zipfile.ZipFile(output) as archive:
                self.assertEqual(archive.namelist(), ["GitHub_Project_Health.twb"])
                after = ET.fromstring(archive.read("GitHub_Project_Health.twb"))
            validate(after)
            self.assertFalse(after.findall(".//properties[@context='extract']"))
            self.assertFalse(any("[Extract]" in r.get("table", "") for r in after.findall(".//relation")))
            self.assertEqual(
                [(d.get("name"), [c.attrib for c in d.findall("column")]) for d in before.findall("./datasources/datasource")],
                [(d.get("name"), [c.attrib for c in d.findall("column")]) for d in after.findall("./datasources/datasource")],
            )
            self.assertEqual(
                [ET.tostring(r) for r in before.findall(".//relationship")],
                [ET.tostring(r) for r in after.findall(".//relationship")],
            )
            self.assertTrue(all(r.get("type") == "text" for r in after.findall(".//relation[@connection]")))
            for record in after.findall(".//metadata-record[@class='column']"):
                parent = record.findtext("parent-name", "").strip("[]")
                if parent in QUERIES:
                    expected = types[QUERIES[parent]][record.findtext("remote-name")]
                    self.assertEqual(record.findtext("remote-type"), str(expected))


if __name__ == "__main__":
    unittest.main()
