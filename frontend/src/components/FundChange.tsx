import type { FundChange } from "../api/types";

// Direction pairs color with an arrow + word, never color alone.
const META: Record<FundChange, { icon: string; label: string; color: string }> = {
  new: { icon: "＋", label: "New", color: "var(--div-pos)" },
  added: { icon: "▲", label: "Added", color: "var(--div-pos)" },
  held: { icon: "＝", label: "Held", color: "var(--ink-2)" },
  reduced: { icon: "▼", label: "Reduced", color: "var(--div-neg)" },
  exited: { icon: "✕", label: "Exited", color: "var(--div-neg)" },
};

export default function FundChangeTag({ change }: { change: FundChange }) {
  const m = META[change];
  return (
    <span className="whitespace-nowrap text-xs font-medium" style={{ color: m.color }}>
      {m.icon} {m.label}
    </span>
  );
}

export const money = (v: number | null) =>
  v === null
    ? "—"
    : v >= 1e9
      ? `$${(v / 1e9).toFixed(2)}B`
      : v >= 1e6
        ? `$${(v / 1e6).toFixed(1)}M`
        : `$${Math.round(v).toLocaleString()}`;

export function shareDelta(shares: number | null, prev: number | null) {
  if (prev === null || !prev || shares === null) return "";
  const pct = ((shares - prev) / prev) * 100;
  return `${pct >= 0 ? "+" : ""}${pct.toFixed(0)}% shares`;
}
