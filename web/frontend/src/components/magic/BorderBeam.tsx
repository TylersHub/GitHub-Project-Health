// Adapted from Magic UI "Border Beam" (MIT, github.com/magicuidesign/magicui), ported to Tailwind 3.
import { motion, type MotionStyle } from "motion/react";

export function BorderBeam({ size = 90, duration = 5, colorFrom = "rgb(var(--brand))", colorTo = "rgb(var(--waiting))", borderWidth = 2 }:
  { size?: number; duration?: number; colorFrom?: string; colorTo?: string; borderWidth?: number }) {
  const mask = "linear-gradient(transparent, transparent), linear-gradient(#000, #000)";
  return (
    <div aria-hidden className="pointer-events-none absolute inset-0 rounded-[inherit]"
      style={{ border: `${borderWidth}px solid transparent`, maskImage: mask, WebkitMaskImage: mask, maskClip: "padding-box, border-box",
        WebkitMaskClip: "padding-box, border-box", maskComposite: "intersect", WebkitMaskComposite: "source-in" } as React.CSSProperties}>
      <motion.div className="absolute aspect-square"
        style={{ width: size, offsetPath: `rect(0 auto auto 0 round ${size}px)`,
          background: `linear-gradient(to left, ${colorFrom}, ${colorTo}, transparent)` } as MotionStyle}
        initial={{ offsetDistance: "0%" }} animate={{ offsetDistance: ["0%", "100%"] }}
        transition={{ repeat: Infinity, ease: "linear", duration }} />
    </div>
  );
}
