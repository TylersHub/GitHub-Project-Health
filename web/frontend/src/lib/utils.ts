import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export const cn = (...inputs: ClassValue[]) => twMerge(clsx(inputs));
export const pct = (v: number | string | null | undefined) =>
  v === null || v === undefined || v === "" ? "n/a" : `${Math.round(Number(v) * 100)}%`;
export const fixed = (v: number | string | null | undefined, digits = 2) =>
  v === null || v === undefined || v === "" ? "n/a" : Number(v).toFixed(digits);
