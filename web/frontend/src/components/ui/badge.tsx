import { cn } from "@/lib/utils";

type Tone = "answered" | "waiting" | "neutral";
const tones: Record<Tone, string> = {
  answered: "bg-answered/12 text-answered ring-answered/30",
  waiting: "bg-waiting/12 text-waiting ring-waiting/30",
  neutral: "bg-rule/50 text-muted ring-rule",
};

export function Badge({ tone = "neutral", className, children }: { tone?: Tone; className?: string; children: React.ReactNode }) {
  return (
    <span className={cn("inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[13px] font-medium ring-1 ring-inset", tones[tone], className)}>
      {children}
    </span>
  );
}
