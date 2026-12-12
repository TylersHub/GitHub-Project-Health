import { useMemo } from "react";
import type { StudyRepo } from "@/lib/api";
import { pct } from "@/lib/utils";

/** Every study repository as a dot, placed by its share of unanswered issues; the highlighted one on top. */
export function StudyStrip({ repos, highlight, label }: { repos: StudyRepo[]; highlight: number; label: string }) {
  const W = 720, H = 132, pad = 20, base = H - 16;
  const x = (v: number) => pad + v * (W - 2 * pad);
  const dots = useMemo(() => {
    let seed = 11;
    const rand = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
    return repos.filter((r) => r.unanswered !== null).map((r) => ({ ...r, cy: 34 + rand() * 62 }));
  }, [repos]);
  const cx = x(highlight);
  const anchor = highlight > 0.75 ? "end" : highlight < 0.25 ? "start" : "middle";
  return (
    <svg viewBox={`0 0 ${W} ${H + 18}`} className="block h-auto w-full overflow-visible" role="img"
      aria-label={`${label}: ${pct(highlight)} of issues unanswered, among ${dots.length} study repositories`}>
      <line x1={pad} x2={W - pad} y1={base} y2={base} className="stroke-rule" />
      {[0.25, 0.5, 0.75].map((t) => (
        <line key={t} x1={x(t)} x2={x(t)} y1={base - 4} y2={base + 4} className="stroke-rule" />
      ))}
      {dots.map((d) => (
        <circle key={d.repository} cx={x(d.unanswered as number)} cy={d.cy} r={d.neglected ? 5.5 : 4}
          className={d.neglected ? "fill-waiting" : "fill-muted"} fillOpacity={d.neglected ? 0.95 : 0.35}>
          <title>{`${d.repository}: ${pct(d.unanswered)} unanswered${d.neglected ? ", neglected" : ""}`}</title>
        </circle>
      ))}
      <line x1={cx} x2={cx} y1={18} y2={base} className="stroke-ink" strokeWidth={2} />
      <circle cx={cx} cy={64} r={10} className="fill-brand stroke-surface" strokeWidth={3} />
      <text x={cx} y={11} textAnchor={anchor} className="fill-ink text-[13px] font-semibold">{`${label}, ${pct(highlight)}`}</text>
      <text x={pad} y={H + 12} className="fill-muted text-[12px]">0% unanswered</text>
      <text x={W / 2} y={H + 12} textAnchor="middle" className="fill-muted text-[12px]">50%</text>
      <text x={W - pad} y={H + 12} textAnchor="end" className="fill-muted text-[12px]">100% unanswered</text>
    </svg>
  );
}
