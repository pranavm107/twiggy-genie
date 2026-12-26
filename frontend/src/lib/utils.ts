import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

/**
 * Format an integer-paise monetary value as INR.
 * Rejects undefined, null, NaN, and Infinity without silently substituting 0.
 */
export function formatInrFromPaise(paise: number | null | undefined): string {
  if (typeof paise !== "number" || !Number.isFinite(paise)) {
    return "Price unavailable";
  }
  return `₹${(paise / 100).toFixed(2)}`;
}

