// Circular gauge adapted from Magic UI "Animated Circular Progress Bar" (MIT), with the model's flag line marked.
import { motion } from "motion/react";

export function Gauge({ value, threshold, flagged, label }: { value: number; threshold: number; flagged: boolean; label: string }) {
  const r = 44, c = 2 * Math.PI * r;
  const tickAngle = threshold * 360 - 90;
  const tx = 50 + 50 * Math.cos((tickAngle * Math.PI) / 180) * 0.88, ty = 50 + 50 * Math.sin((tickAngle * Math.PI) / 180) * 0.88;
  const tx2 = 50 + 50 * Math.cos((tickAngle * Math.PI) / 180) * 1.0, ty2 = 50 + 50 * Math.sin((tickAngle * Math.PI) / 180) * 1.0;
  return (
    <figure className="flex flex-col items-center gap-3">
      <div className="relative h-32 w-32" role="img" aria-label={`${label}: score ${value.toFixed(2)}, flag line ${threshold}${flagged ? ", flagged" : ""}`}>
        <svg viewBox="0 0 100 100" className="h-full w-full -rotate-0 overflow-visible">
          <circle cx="50" cy="50" r={r} fill="none" strokeWidth="9" className="stroke-rule" />
          <motion.circle cx="50" cy="50" r={r} fill="none" strokeWidth="9" strokeLinecap="round"
            className={flagged ? "stroke-waiting" : "stroke-brand"} transform="rotate(-90 50 50)"
            strokeDasharray={c} initial={{ strokeDashoffset: c }} animate={{ strokeDashoffset: c * (1 - Math.max(0.005, value)) }}
            transition={{ duration: 1.1, ease: "easeOut", delay: 0.2 }} />
          <line x1={tx} y1={ty} x2={tx2} y2={ty2} strokeWidth="2.5" className="stroke-ink" />
        </svg>
        <div className="absolute inset-0 flex flex-col items-center justify-center">
          <span className="font-display text-[30px] font-bold tabular-nums leading-none">{value.toFixed(2)}</span>
          <span className="mt-1 text-[11px] text-muted">{flagged ? "flagged" : "low risk"}</span>
        </div>
      </div>
      <figcaption className="text-[14px] font-medium text-muted">{label}</figcaption>
    </figure>
  );
}
