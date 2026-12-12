// Adapted from Magic UI "Animated Grid Pattern" (MIT, github.com/magicuidesign/magicui).
import { useCallback, useEffect, useId, useRef, useState } from "react";
import { motion, useReducedMotion } from "motion/react";
import { cn } from "@/lib/utils";

type Square = { id: number; pos: [number, number]; iteration: number };

export function AnimatedGridPattern({ width = 44, height = 44, numSquares = 28, maxOpacity = 0.35, duration = 3.5, className }:
  { width?: number; height?: number; numSquares?: number; maxOpacity?: number; duration?: number; className?: string }) {
  const id = useId();
  const ref = useRef<SVGSVGElement | null>(null);
  const reduce = useReducedMotion();
  const [dim, setDim] = useState({ w: 0, h: 0 });
  const [squares, setSquares] = useState<Square[]>([]);
  const pos = useCallback((): [number, number] =>
    [Math.floor((Math.random() * dim.w) / width), Math.floor((Math.random() * dim.h) / height)], [dim, width, height]);
  useEffect(() => {
    if (dim.w && dim.h) setSquares(Array.from({ length: reduce ? 0 : numSquares }, (_, i) => ({ id: i, pos: pos(), iteration: 0 })));
  }, [dim, numSquares, pos, reduce]);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setDim((d) =>
      d.w === e.contentRect.width && d.h === e.contentRect.height ? d : { w: e.contentRect.width, h: e.contentRect.height }));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return (
    <svg ref={ref} aria-hidden className={cn("pointer-events-none absolute inset-0 h-full w-full fill-brand/40 stroke-rule/70", className)}>
      <defs>
        <pattern id={id} width={width} height={height} patternUnits="userSpaceOnUse" x={-1} y={-1}>
          <path d={`M.5 ${height}V.5H${width}`} fill="none" />
        </pattern>
      </defs>
      <rect width="100%" height="100%" fill={`url(#${id})`} strokeWidth={0} />
      <svg x={-1} y={-1} className="overflow-visible">
        {squares.map(({ pos: [sx, sy], id: sid, iteration }, i) => (
          <motion.rect key={`${sid}-${iteration}`} width={width - 1} height={height - 1} x={sx * width + 1} y={sy * height + 1}
            fill="currentColor" strokeWidth={0} className="text-brand"
            initial={{ opacity: 0 }} animate={{ opacity: maxOpacity }}
            transition={{ duration, repeat: 1, delay: i * 0.12, repeatType: "reverse" }}
            onAnimationComplete={() => setSquares((cur) => cur.map((q) => (q.id === sid ? { ...q, pos: pos(), iteration: q.iteration + 1 } : q)))} />
        ))}
      </svg>
    </svg>
  );
}
