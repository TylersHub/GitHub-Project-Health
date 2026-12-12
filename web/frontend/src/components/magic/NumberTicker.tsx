// Adapted from Magic UI "Number Ticker" (MIT, github.com/magicuidesign/magicui).
// Starts on mount (not when scrolled into view) so the real value always shows, and exposes it to screen readers.
import { useEffect, useRef } from "react";
import { useMotionValue, useReducedMotion, useSpring } from "motion/react";
import { cn } from "@/lib/utils";

export function NumberTicker({ value, decimalPlaces = 0, delay = 0, className }:
  { value: number; decimalPlaces?: number; delay?: number; className?: string }) {
  const ref = useRef<HTMLSpanElement>(null);
  const reduce = useReducedMotion();
  const format = (v: number) => Intl.NumberFormat("en-US", {
    minimumFractionDigits: decimalPlaces, maximumFractionDigits: decimalPlaces }).format(Number(v.toFixed(decimalPlaces)));
  const motionValue = useMotionValue(reduce ? value : 0);
  const spring = useSpring(motionValue, { damping: 40, stiffness: 140 });
  useEffect(() => {
    const t = setTimeout(() => motionValue.set(value), delay * 1000);
    return () => clearTimeout(t);
  }, [value, delay, motionValue]);
  useEffect(() => spring.on("change", (v) => { if (ref.current) ref.current.textContent = format(v); }), [spring]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <span className={cn("inline-block tabular-nums", className)}>
      <span ref={ref} aria-hidden>{reduce ? format(value) : "0"}</span>
      <span className="sr-only">{format(value)}</span>
    </span>
  );
}
