// Adapted from Magic UI "Magic Card" (MIT, github.com/magicuidesign/magicui): a border and glow that follow the pointer.
import { motion, useMotionTemplate, useMotionValue } from "motion/react";
import { cn } from "@/lib/utils";

export function MagicCard({ children, className, size = 260 }: { children: React.ReactNode; className?: string; size?: number }) {
  const x = useMotionValue(-size);
  const y = useMotionValue(-size);
  const border = useMotionTemplate`linear-gradient(rgb(var(--surface)) 0 0) padding-box,
    radial-gradient(${size}px circle at ${x}px ${y}px, rgb(var(--brand) / 0.8), rgb(var(--rule) / 0.7) 70%, rgb(var(--rule) / 0.7) 100%) border-box`;
  const glow = useMotionTemplate`radial-gradient(${size}px circle at ${x}px ${y}px, rgb(var(--brand) / 0.06), transparent 100%)`;
  return (
    <motion.div style={{ background: border }}
      onPointerMove={(e) => { const r = e.currentTarget.getBoundingClientRect(); x.set(e.clientX - r.left); y.set(e.clientY - r.top); }}
      onPointerLeave={() => { x.set(-size); y.set(-size); }}
      className={cn("group relative isolate overflow-hidden rounded-3xl border border-transparent", className)}>
      <motion.div aria-hidden style={{ background: glow }} className="pointer-events-none absolute inset-0 z-0 opacity-0 transition-opacity duration-300 group-hover:opacity-100" />
      <div className="relative z-10 h-full">{children}</div>
    </motion.div>
  );
}
