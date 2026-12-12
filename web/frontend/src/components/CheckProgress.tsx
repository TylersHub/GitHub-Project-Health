// Live log panel in the style of Magic UI "Terminal" (MIT, github.com/magicuidesign/magicui).
import { motion } from "motion/react";
import type { Job } from "@/lib/api";
import { BorderBeam } from "@/components/magic/BorderBeam";

// What the check does, in order. The server reports real progress lines; steps are never ticked off on a timer.
const STEPS = [
  "Download commits, issues, pull requests and reviews from GitHub",
  "Remove bots and merge duplicate identities",
  "Rebuild the study features with the warehouse SQL",
  "Follow every request for 90 days to see who got an answer",
  "Score with Model A and Model B",
];

export function CheckProgress({ job }: { job: Job }) {
  const s = Math.round(job.elapsed_seconds);
  const clock = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  return (
    <div className="relative max-w-[720px] overflow-hidden rounded-3xl border border-rule bg-surface" aria-live="polite">
      <BorderBeam size={120} duration={4} />
      <div className="flex items-center justify-between border-b border-rule px-5 py-3">
        <div className="flex gap-2" aria-hidden>
          <i className="h-2.5 w-2.5 rounded-full bg-waiting/80" /><i className="h-2.5 w-2.5 rounded-full bg-brand/70" /><i className="h-2.5 w-2.5 rounded-full bg-answered/80" />
        </div>
        <span className="font-mono text-[13px] text-muted">checking {job.repository} · <span className="tabular-nums">{clock}</span></span>
      </div>
      <pre className="m-0 overflow-x-auto p-5 font-mono text-[13.5px] leading-7">
        <code>
          <span className="text-muted">$ </span>python -m ml.health {job.repository} --json{"\n"}
          {STEPS.map((step, i) => (
            <motion.span key={step} initial={{ opacity: 0, y: -4 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.3, delay: i * 0.15 }}
              className="block text-muted">
              <span className="text-brand">{i + 1}.</span> {step}
            </motion.span>
          ))}
          <span className="block pt-2 text-ink">{job.progress ? `› ${job.progress}` : "› Working. Busy repositories take longer."}</span>
          <span className="inline-block h-4 w-2 translate-y-0.5 animate-pulse bg-brand" aria-hidden />
        </code>
      </pre>
    </div>
  );
}
