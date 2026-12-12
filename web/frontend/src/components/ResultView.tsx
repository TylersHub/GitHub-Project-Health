// Result laid out as a bento grid (bento design skill, github.com/bergside/awesome-design-skills),
// with Magic UI cards, number tickers and gauges.
import { ExternalLink } from "lucide-react";
import { motion } from "motion/react";
import type { HealthReport, StudyRepo } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { MagicCard } from "@/components/magic/MagicCard";
import { NumberTicker } from "@/components/magic/NumberTicker";
import { Gauge } from "@/components/magic/Gauge";
import { StudyStrip } from "@/components/StudyStrip";
import { cn, fixed, pct } from "@/lib/utils";

const MODEL_NAMES: Record<string, string> = { model_a: "Model A", model_b: "Model B" };

function Tile({ className, title, note, children, delay = 0 }:
  { className?: string; title?: string; note?: React.ReactNode; children: React.ReactNode; delay?: number }) {
  return (
    <motion.div initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.4, delay, ease: "easeOut" }} className={className}>
      <MagicCard className="h-full">
        <div className="flex h-full flex-col p-6">
          {title && <h3 className="text-[15px] font-semibold text-muted">{title}</h3>}
          {note && <p className="mt-1 text-[13.5px] text-muted/90">{note}</p>}
          <div className={cn("flex-1", title && "mt-4")}>{children}</div>
        </div>
      </MagicCard>
    </motion.div>
  );
}

export function ResultView({ report, studyRepos }: { report: HealthReport; studyRepos: StudyRepo[] }) {
  const h = report.health;
  const m = report.metrics ?? {};
  const eligible = h.eligible_requests ?? 0;
  const neglected = h.neglected_requests ?? 0;
  const answered = eligible - neglected;
  const tone = h.status === "neglect_observed" ? "waiting" : h.status === "below_neglect_threshold" ? "answered" : "neutral";
  const scored = report.model.status === "exploratory" && report.model.scores;

  return (
    <article className="space-y-6">
      <header className="flex flex-wrap items-center gap-3">
        <h2 className="font-display text-[30px] font-bold leading-tight">
          <a href={report.url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-2 hover:text-brand">
            {report.repository}<ExternalLink className="h-5 w-5" aria-label="opens on GitHub" />
          </a>
        </h2>
        <Badge tone={tone}>{h.label}</Badge>
        <span className="w-full text-[15px] text-muted">
          {report.language ?? "Unknown language"}, {Number(report.current_stars ?? 0).toLocaleString()} stars, measured up to {report.cutoff}.
        </span>
      </header>

      <div className="grid grid-cols-1 gap-4 md:grid-cols-6">
        <Tile className="md:col-span-4" title="Requests in the last eight months">
          {eligible > 0 ? (
            <>
              <p className={cn("font-display text-[clamp(28px,4vw,40px)] font-bold leading-tight",
                tone === "waiting" && "text-waiting", tone === "answered" && "text-answered")}>
                <NumberTicker value={neglected} /> of <NumberTicker value={eligible} /> went unanswered.
              </p>
              <div className="mt-5 flex h-4 overflow-hidden rounded-full bg-rule" role="img" aria-label={`${answered} answered, ${neglected} unanswered`}>
                <motion.div className="bg-answered" initial={{ width: 0 }} animate={{ width: `${(100 * answered) / eligible}%` }} transition={{ duration: 0.8, delay: 0.3 }} />
                <motion.div className="bg-waiting" initial={{ width: 0 }} animate={{ width: `${(100 * neglected) / eligible}%` }} transition={{ duration: 0.8, delay: 0.5 }} />
              </div>
              <div className="mt-2 flex flex-wrap gap-x-6 gap-y-1 text-[14px] text-muted">
                <span><i className="mr-1.5 inline-block h-2.5 w-2.5 rounded-sm bg-answered" />{answered} answered by a person</span>
                <span><i className="mr-1.5 inline-block h-2.5 w-2.5 rounded-sm bg-waiting" />{neglected} no reply in 30 days, still open at 90</span>
              </div>
            </>
          ) : (
            <p className="text-[17px]">{h.reason ?? report.reason ?? "No requests qualified for follow up yet."}</p>
          )}
        </Tile>

        <Tile className="md:col-span-2" title="Answered by a person" delay={0.08}>
          <p className="font-display text-[56px] font-bold leading-none text-answered">
            {eligible > 0 ? <><NumberTicker value={Math.round((100 * answered) / eligible)} />%</> : "n/a"}
          </p>
          <p className="mt-3 text-[13.5px] text-muted">
            Neglected means at least {h.neglect_threshold_percent}% of at least {h.minimum_eligible_requests} requests went unanswered.
          </p>
        </Tile>

        <Tile className="md:col-span-3" title="Risk score from the models" note="Ranks risk on the study's scale; not a probability." delay={0.16}>
          {scored ? (
            <>
              <div className="flex flex-wrap justify-around gap-6">
                {Object.entries(report.model.scores!).map(([key, s]) => (
                  <Gauge key={key} label={MODEL_NAMES[key] ?? key} value={s.score} threshold={report.model.decision_threshold ?? 0.5} flagged={s.flagged} />
                ))}
              </div>
              <p className="mt-4 text-[13.5px] text-muted">
                The tick marks the flag line at {report.model.decision_threshold}.{" "}
                {report.model.previously_seen_repo ? "This repository was in the study sample." : "Not in the study sample."}
              </p>
            </>
          ) : (
            <p className="text-[15px] text-muted">
              No model score: {(report.model.reasons ?? []).join("; ") || "the models need 12 months of activity to score a repository."}
            </p>
          )}
        </Tile>

        <Tile className="md:col-span-3" title="What we measured, last 12 months" delay={0.24}>
          {Object.keys(m).length > 0 ? (
            <dl className="tabular grid grid-cols-[1fr_auto] gap-x-4 gap-y-2.5 text-[15px]">
              {([
                ["Issues with no reply in 30 days", pct(m.issue_no_response_30d_fraction)],
                ["Days since the last code change", fixed(m.days_since_last_commit, 0)],
                ["People who committed code", fixed(m.human_contributors, 0)],
                ["Code changes by people", fixed(m.human_commits, 0)],
                ["Open issues", fixed(m.open_issues, 0)],
                ["Bus factor (people behind 80% of commits)", fixed(m.bf80, 0)],
              ] as const).map(([k, v]) => (
                <div key={k} className="contents"><dt className="text-muted">{k}</dt><dd className="text-right font-semibold">{v}</dd></div>
              ))}
            </dl>
          ) : (
            <p className="text-[15px] text-muted">Metrics need 12 months of repository history.</p>
          )}
        </Tile>

        {m.issue_no_response_30d_fraction != null && studyRepos.length > 0 && (
          <Tile className="md:col-span-6" title="Next to the 250 study repositories" delay={0.32}
            note="Each dot is a study repository, placed by its share of issues with no reply within 30 days. Pink dots ended up neglected.">
            <StudyStrip repos={studyRepos} highlight={Number(m.issue_no_response_30d_fraction)} label={report.repository} />
          </Tile>
        )}
      </div>

      <details>
        <summary className="cursor-pointer text-brand">Full report as JSON</summary>
        <pre className="mt-3 max-h-80 overflow-auto rounded-2xl border border-rule bg-surface p-4 font-mono text-[12px]">{JSON.stringify(report, null, 2)}</pre>
      </details>
    </article>
  );
}
