import type { Study } from "@/lib/api";
import { Panel, SectionTitle } from "@/components/ui/panel";
import { fixed, pct } from "@/lib/utils";

const NAMES: [string, string, string][] = [
  ["dummy", "Baseline", "Always says healthy"],
  ["model_a", "Model A", "Activity, team size, unanswered requests"],
  ["model_b", "Model B", "Model A plus who does the work"],
];

export function ModelResults({ study }: { study: Study }) {
  const m = study.models;
  if (!m) return <p className="text-muted">No training run yet. One is created with the first check.</p>;
  return (
    <div className="space-y-6">
      <p className="max-w-[64ch] text-muted">
        Out of fold results on the 200 randomly sampled study repositories, 4 of them neglected. Accuracy rewards guessing
        "healthy", so the baseline looks best on it and catches nothing. Read recall and ROC AUC.
      </p>
      <div className="grid gap-4 sm:grid-cols-3">
        {NAMES.filter(([k]) => m[k]).map(([k, name, what]) => (
          <Panel key={k}>
            <SectionTitle title={name} note={what} />
            <dl className="tabular grid grid-cols-2 gap-y-2 text-[15px]">
              <dt className="text-muted">Recall</dt><dd className="text-right font-semibold">{pct(m[k].recall)}</dd>
              <dt className="text-muted">ROC AUC</dt><dd className="text-right font-semibold">{fixed(m[k].roc_auc, 3)}</dd>
              <dt className="text-muted">Precision</dt><dd className="text-right">{pct(m[k].precision)}</dd>
              <dt className="text-muted">Accuracy</dt><dd className="text-right">{pct(m[k].accuracy)}</dd>
              <dt className="text-muted">Caught</dt><dd className="text-right">{m[k].true_positive} of {Number(m[k].true_positive) + Number(m[k].false_negative)}</dd>
            </dl>
          </Panel>
        ))}
      </div>
      <p className="text-[14px] text-muted">Training run {study.training_run}. Bootstrap test of Model B against Model A: no significant difference.</p>
    </div>
  );
}
