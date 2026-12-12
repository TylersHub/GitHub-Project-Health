// One main card, one comparison strip, details tucked away. Card styling from Magic UI (MIT);
// the bento idea (github.com/bergside/awesome-design-skills) kept to two clear blocks.
import { ChevronDown, ExternalLink } from "lucide-react";
import { motion } from "motion/react";
import type { HealthReport, StudyRepo } from "@/lib/api";
import { MagicCard } from "@/components/magic/MagicCard";
import { NumberTicker } from "@/components/magic/NumberTicker";
import { Gauge } from "@/components/magic/Gauge";
import { StudyStrip } from "@/components/StudyStrip";
import { cn, fixed, pct } from "@/lib/utils";

const MODEL_NAMES: Record<string, string> = { model_a: "Model A", model_b: "Model B" };

export function ResultView({ report, studyRepos }: { report: HealthReport; studyRepos: StudyRepo[] }) {
  const h = report.health;
  const m = report.metrics ?? {};
  const eligible = h.eligible_requests ?? 0;
  const neglected = h.neglected_requests ?? 0;
  const answered = eligible - neglected;
  const share = eligible ? Math.round((100 * answered) / eligible) : null;
  const neglect = h.status === "neglect_observed";
  const scored = report.model.status === "exploratory" && report.model.scores;

  return (
    <motion.article initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.45, ease: "easeOut" }} className="space-y-5">
      <MagicCard>
        <div className="grid gap-10 p-7 sm:p-9 lg:grid-cols-[1.4fr_1fr] lg:items-center">
          <div>
            <a href={report.url} target="_blank" rel="noopener noreferrer"
              className="inline-flex items-center gap-1.5 text-[15px] font-medium text-muted hover:text-brand">
              {report.repository}<ExternalLink className="h-3.5 w-3.5" aria-label="opens on GitHub" />
            </a>
            {share !== null ? (
              <>
                <p className="mt-4 font-display text-[clamp(56px,9vw,96px)] font-bold leading-[0.9] tracking-[-0.03em]">
                  <span className={neglect ? "text-waiting" : "text-answered"}><NumberTicker value={share} />%</span>
                </p>
                <p className="mt-3 text-[19px] leading-snug">
                  of requests got an answer from a person.{" "}
                  <span className="text-muted">{neglected} of {eligible} went unanswered in the last eight months.</span>
                </p>
                <div className="mt-6 flex h-2 max-w-[440px] overflow-hidden rounded-full bg-rule" role="img" aria-label={`${answered} answered, ${neglected} unanswered`}>
                  <motion.div className="bg-answered" initial={{ width: 0 }} animate={{ width: `${(100 * answered) / eligible}%` }} transition={{ duration: 0.8, delay: 0.3 }} />
                  <motion.div className="bg-waiting" initial={{ width: 0 }} animate={{ width: `${(100 * neglected) / eligible}%` }} transition={{ duration: 0.8, delay: 0.5 }} />
                </div>
              </>
            ) : (
              <p className="mt-4 max-w-[36ch] font-display text-[28px] font-bold leading-tight">{h.reason ?? report.reason ?? h.label}</p>
            )}
            <p className={cn("mt-6 inline-flex items-center gap-2 text-[14px] font-medium", neglect ? "text-waiting" : "text-answered")}>
              <i className={cn("h-2 w-2 rounded-full", neglect ? "bg-waiting" : "bg-answered")} />
              {neglect ? "Maintenance neglect observed" : h.status === "below_neglect_threshold" ? "Healthy: below the neglect threshold" : h.label}
            </p>
          </div>

          <div className="flex flex-col items-center gap-4 lg:border-l lg:border-rule/70 lg:pl-10">
            {scored ? (
              <>
                <div className="flex gap-8">
                  {Object.entries(report.model.scores!).map(([key, s]) => (
                    <Gauge key={key} label={MODEL_NAMES[key] ?? key} value={s.score} threshold={report.model.decision_threshold ?? 0.5} flagged={s.flagged} />
                  ))}
                </div>
                <p className="text-center text-[13px] text-muted">Risk scores. The tick is the flag line at {report.model.decision_threshold}.</p>
              </>
            ) : (
              <p className="max-w-[30ch] text-center text-[14px] text-muted">
                No model score: {(report.model.reasons ?? []).join("; ") || "the models need 12 months of activity."}
              </p>
            )}
          </div>
        </div>
      </MagicCard>

      {m.issue_no_response_30d_fraction != null && studyRepos.length > 0 && (
        <MagicCard>
          <div className="p-7 sm:p-9">
            <p className="mb-2 text-[15px] font-medium text-muted">Among the 250 repositories we studied</p>
            <StudyStrip repos={studyRepos} highlight={Number(m.issue_no_response_30d_fraction)} label={report.repository} />
            <p className="mt-3 text-[13px] text-muted">Share of issues with no reply in 30 days. Pink dots ended up neglected.</p>
          </div>
        </MagicCard>
      )}

      <details className="group rounded-3xl border border-rule/70 px-7 py-5 sm:px-9">
        <summary className="flex cursor-pointer list-none items-center justify-between text-[15px] font-medium">
          Details
          <ChevronDown className="h-4 w-4 text-muted transition-transform group-open:rotate-180" aria-hidden />
        </summary>
        <dl className="tabular mt-5 grid max-w-[560px] grid-cols-[1fr_auto] gap-x-6 gap-y-2.5 text-[15px]">
          {([
            ["Stars", Number(report.current_stars ?? 0).toLocaleString()],
            ["Language", report.language ?? "Unknown"],
            ["Measured up to", report.cutoff],
            ["Issues with no reply in 30 days", pct(m.issue_no_response_30d_fraction)],
            ["Days since the last code change", fixed(m.days_since_last_commit, 0)],
            ["People who committed code", fixed(m.human_contributors, 0)],
            ["Code changes by people", fixed(m.human_commits, 0)],
            ["Open issues", fixed(m.open_issues, 0)],
            ["Bus factor (people behind 80% of commits)", fixed(m.bf80, 0)],
            ["In the study sample", report.model.previously_seen_repo ? "Yes" : "No"],
          ] as const).map(([k, v]) => (
            <div key={k} className="contents"><dt className="text-muted">{k}</dt><dd className="text-right">{v}</dd></div>
          ))}
        </dl>
        <details className="mt-5">
          <summary className="cursor-pointer text-[14px] text-brand">Full report as JSON</summary>
          <pre className="mt-3 max-h-72 overflow-auto rounded-2xl bg-paper p-4 font-mono text-[12px]">{JSON.stringify(report, null, 2)}</pre>
        </details>
      </details>
    </motion.article>
  );
}
