import { cn, fixed } from "@/lib/utils";

/** A 0 to 1 risk score as a filled track, with the flag line marked. */
export function ScoreGauge({ name, score, threshold, flagged }: { name: string; score: number; threshold: number; flagged: boolean }) {
  return (
    <div className="grid grid-cols-[84px_1fr_52px] items-center gap-4">
      <span className="font-semibold">{name}</span>
      <div className="relative h-2.5 rounded-full bg-rule" role="img" aria-label={`${name} score ${fixed(score)}, flag line ${threshold}`}>
        <div className={cn("absolute inset-y-0 left-0 rounded-full", flagged ? "bg-waiting" : "bg-ink")}
          style={{ width: `${Math.max(1.5, score * 100)}%` }} />
        <div className="absolute -inset-y-2 w-0.5 bg-ink" style={{ left: `calc(${threshold * 100}% - 1px)` }} title={`Flag line ${threshold}`} />
      </div>
      <span className="tabular text-right">{fixed(score)}</span>
    </div>
  );
}
