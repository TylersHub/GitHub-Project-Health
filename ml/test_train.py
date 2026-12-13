"""Offline tests for the machine learning workflow."""

import json
from contextlib import redirect_stderr
from io import StringIO
import shutil
import tempfile
import unittest
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from ml import ab_test, score, train
from pipeline import run


class TrainingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.features, cls.target, cls.cohort = train.load_export(train.DATA_DIR)

    def copy_export(self, path):
        for name in train.INPUT_FILES:
            shutil.copyfile(train.DATA_DIR / name, path / name)

    def test_local_file_options_never_silently_select_supabase(self):
        for entry, argv in [(train.main, ["--data-dir", "unused"]),
                            (ab_test.main, ["--labels", "unused"]),
                            (run.main, ["--data-dir", "unused"])]:
            with self.subTest(entry=entry.__module__), redirect_stderr(StringIO()) as errors:
                with self.assertRaises(SystemExit) as stopped:
                    entry(argv)
                self.assertIn("--source csv", errors.getvalue() + str(stopped.exception))

    def test_bad_repository_ids_are_rejected(self):
        for change in ("duplicate", "unmatched"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as temporary:
                data_dir = Path(temporary)
                self.copy_export(data_dir)
                path = data_dir / "labels.csv"
                labels = pd.read_csv(path)
                replacement = labels.loc[1, "repo_id"] if change == "duplicate" else 9876543210123
                labels.loc[0, "repo_id"] = replacement
                labels.to_csv(path, index=False)
                with self.assertRaisesRegex(ValueError, "unique positive repo_id|IDs must match"):
                    train.load_export(data_dir)

    def test_invalid_labels_are_rejected(self):
        for label, error in ((2, "binary"), (0, "Outcome labels disagree")):
            with self.subTest(label=label), tempfile.TemporaryDirectory() as temporary:
                data_dir = Path(temporary)
                self.copy_export(data_dir)
                audit = pd.read_csv(data_dir / "ghph_outcome_audit.csv")
                exactly_70 = audit["total_neglected_requests"] * 100 == audit["total_eligible_requests"] * 70
                self.assertEqual(exactly_70.sum(), 4)
                repo_id = audit.loc[exactly_70, "repo_id"].iloc[0]
                path = data_dir / "labels.csv"
                labels = pd.read_csv(path)
                labels.loc[labels["repo_id"].eq(repo_id), train.TARGET] = label
                labels.to_csv(path, index=False)
                with self.assertRaisesRegex(ValueError, error):
                    train.load_export(data_dir)

    def test_insufficient_outcome_evidence_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = Path(temporary)
            self.copy_export(data_dir)
            path = data_dir / "ghph_outcome_audit.csv"
            audit = pd.read_csv(path)
            audit.loc[0, ["eligible_issues", "eligible_prs", "total_eligible_requests"]] = [4, 0, 4]
            audit.loc[0, ["neglected_issues", "neglected_prs", "total_neglected_requests"]] = [0, 0, 0]
            audit.to_csv(path, index=False)
            with self.assertRaisesRegex(ValueError, "Invalid audit request totals"):
                train.load_export(data_dir)

    def test_preprocessing_uses_only_training_values_and_selected_features(self):
        features = pd.DataFrame({column: [1.0, 2.0, 3.0, 4.0] for column in train.ENHANCED})
        features["top_reviewer_share"] = [0.1, np.nan, 0.3, np.nan]
        target = pd.Series([0, 1, 0, 1])
        model = train.fit_model("model_b", features, target)
        transformer = model.named_steps["preprocess"]
        self.assertEqual(tuple(transformer.transformers_[0][2]), train.ENHANCED)
        self.assertEqual(train.ENHANCED[:len(train.BASELINE)], train.BASELINE)
        imputer = transformer.named_transformers_["selected"].named_steps["simpleimputer"]
        self.assertAlmostEqual(imputer.statistics_[-1], 0.2)

        held_out = features.iloc[[1, 2]].assign(neglected_rate=[0.0, 1.0], repo_id=[100, 200])
        held_out.loc[2, "top_reviewer_share"] = 999.0
        self.assertTrue(np.isfinite(train.positive_scores(model, held_out)).all())
        np.testing.assert_allclose(train.positive_scores(model, held_out),
                                   train.positive_scores(model, held_out[list(train.ENHANCED)]))
        self.assertAlmostEqual(imputer.statistics_[-1], 0.2)

    def test_too_few_original_positives_are_rejected(self):
        target = self.target.copy()
        original_positives = target.index[self.cohort.eq(train.ORIGINAL) & target.eq(1)]
        target.loc[original_positives[0]] = 0
        with self.assertRaisesRegex(ValueError, "at least 4 original repositories"):
            train.assign_folds(target, self.cohort)

    def test_full_run_writes_cohort_safe_predictions_and_model_artifacts(self):
        with tempfile.TemporaryDirectory() as temporary:
            result = train.run_training(train.DATA_DIR, Path(temporary))
            manifest = json.loads((result / "run_manifest.json").read_text(encoding="utf-8"))
            splits = pd.read_csv(result / "splits.csv", index_col="repo_id")
            predictions = pd.read_csv(result / "predictions.csv")
            results = pd.read_csv(result / "results.csv", index_col="model_id")
            original_ids = self.cohort.index[self.cohort.eq(train.ORIGINAL)]

            self.assertTrue(splits.loc[self.cohort.eq(train.ENRICHMENT), "scoring_fold"].isna().all())
            for _, fold in splits.loc[original_ids].groupby("scoring_fold"):
                self.assertEqual(len(fold), 50)
                self.assertEqual(self.target.loc[fold.index].sum(), 1)
            self.assertEqual(len(predictions), 600)
            self.assertEqual(set(predictions["prediction_type"]), {"development_oof"})
            self.assertEqual(set(predictions["model_id"]), set(train.FEATURES))
            self.assertEqual(manifest["evaluation_status"], "Development only. Independent evaluation pending.")
            for model_id, accuracy in {"dummy": 0.98, "model_a": 0.915, "model_b": 0.915}.items():
                self.assertAlmostEqual(results.loc[model_id, "accuracy"], accuracy)
                self.assertAlmostEqual(manifest["development_diagnostics_at_threshold"][model_id]["accuracy"], accuracy)

            for model_id, rows in predictions.groupby("model_id"):
                self.assertEqual(list(rows["repo_id"]), list(original_ids))
                observed = self.target.loc[rows["repo_id"]].to_numpy()
                self.assertAlmostEqual(results.loc[model_id, "accuracy"],
                                       np.mean(rows["predicted_class"].to_numpy() == observed))
                self.assertTrue(rows["score_class_1"].between(0, 1).all())
                self.assertEqual(list(rows["fold_id"]), list(splits.loc[original_ids, "scoring_fold"]))
                self.assertTrue(rows["predicted_class"].eq(rows["score_class_1"].ge(0.5)).all())
                model = joblib.load(result / manifest["models"][model_id]["artifact"])
                self.assertEqual(len(train.positive_scores(model, self.features.head(3))), 3)
                if model_id != "dummy":
                    self.assertEqual(tuple(model.named_steps["preprocess"].transformers_[0][2]),
                                     train.FEATURES[model_id])

            scores = predictions.pivot(index="repo_id", columns="model_id", values="score_class_1")
            self.assertFalse(np.allclose(scores["model_a"], scores["model_b"]))

            dummy = predictions.loc[predictions["model_id"].eq("dummy"), "score_class_1"]
            np.testing.assert_allclose(dummy, 53 / 200)

            with self.assertRaisesRegex(ValueError, "includes development repositories"):
                score.score_repositories(result, train.DATA_DIR / "features.csv")

            new_input = self.features.head(1).copy()
            new_input.index = pd.Index([self.features.index.max() + 1], name="repo_id")
            feature_file = Path(temporary) / "new_features.csv"
            new_input.drop(columns="bf80").to_csv(feature_file)
            with self.assertRaisesRegex(ValueError, "Missing feature columns: bf80"):
                score.score_repositories(result, feature_file)

            new_input.assign(t0="2025-11-01").to_csv(feature_file)
            with self.assertRaisesRegex(ValueError, "t0 must match the saved run"):
                score.score_repositories(result, feature_file)

            new_input.assign(**train.STUDY, target_definition=train.TARGET_VERSION).to_csv(feature_file)
            new_scores = score.score_repositories(result, feature_file)
            self.assertEqual(set(new_scores["model_id"]), set(train.FEATURES))
            self.assertEqual(set(new_scores["prediction_type"]), {"new_repos"})
            for row in new_scores.itertuples():
                refit = joblib.load(result / manifest["models"][row.model_id]["artifact"])
                self.assertAlmostEqual(row.score_class_1, train.positive_scores(refit, new_input)[0])


if __name__ == "__main__":
    unittest.main()
