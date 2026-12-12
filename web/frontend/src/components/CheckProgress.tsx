// Live log in the style of Magic UI "Terminal" (MIT, github.com/magicuidesign/magicui).
// Shows only progress lines the server actually sent.
import { motion } from "motion/react";
import { BorderBeam } from "@/components/magic/BorderBeam";

export function CheckProgress({ repository, lines, elapsed }: { repository: string; lines: string[]; elapsed: number }) {
  const clock = `${Math.floor(elapsed / 60)}:${String(elapsed % 60).padStart(2, "0")}`;
  return (
    <div className="relative max-w-[680px] overflow-hidden rounded-3xl border border-rule/70 bg-surface/60" aria-live="polite">
      <BorderBeam size={120} duration={4} />
      <div className="flex items-center justify-between px-6 pt-5 text-[14px]">
        <span className="font-semibold">Checking {repository}</span>
        <span className="tabular-nums text-muted">{clock}</span>
      </div>
      <pre className="m-0 overflow-x-auto px-6 pb-6 pt-3 font-mono text-[13px] leading-7 text-muted">
        <code>
          {lines.slice(-6).map((line, i, shown) => (
            <motion.span key={`${line}-${i}`} initial={{ opacity: 0 }} animate={{ opacity: 1 }} className={i === shown.length - 1 ? "block text-ink" : "block"}>
              {i === shown.length - 1 ? "› " : "  "}{line}
            </motion.span>
          ))}
          <span className="inline-block h-4 w-2 translate-y-0.5 animate-pulse bg-brand" aria-hidden />
        </code>
      </pre>
    </div>
  );
}
