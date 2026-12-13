import type { FilingItem } from "../api/types";

// 8-K item chips: color + icon + text, never color alone.
const KIND = {
  serious: { icon: "⛔", color: "var(--div-neg)" },
  warning: { icon: "⚠️", color: "var(--div-neg)" },
  earnings: { icon: "📊", color: "var(--div-pos)" },
  info: { icon: "", color: undefined },
} as const;

export default function FilingItems({ items }: { items: FilingItem[] }) {
  if (items.length === 0) return <span className="text-ink-2">—</span>;
  return (
    <span className="flex flex-wrap gap-1">
      {items.map((i) => {
        const k = KIND[i.kind] ?? KIND.info;
        return (
          <span
            key={i.code}
            className="rounded border border-hairline px-1.5 py-0.5 text-xs"
            style={{ color: k.color }}
            title={`8-K Item ${i.code}`}
          >
            {k.icon ? `${k.icon} ` : ""}
            {i.label} <span className="text-muted">{i.code}</span>
          </span>
        );
      })}
    </span>
  );
}
