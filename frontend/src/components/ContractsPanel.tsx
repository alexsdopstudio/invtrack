import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";

const money = (v: number | null) =>
  v === null
    ? "—"
    : v >= 1e9
      ? `$${(v / 1e9).toFixed(2)}B`
      : v >= 1e6
        ? `$${(v / 1e6).toFixed(1)}M`
        : `$${v.toLocaleString()}`;

export default function ContractsPanel({ ticker }: { ticker: string }) {
  const { data } = useQuery({ queryKey: ["contracts", ticker], queryFn: () => api.contracts(ticker) });
  if (!data) return null;
  if (data.length === 0) {
    return (
      <p className="text-sm text-ink-2">
        No federal contract awards matched (or the <code className="text-xs">contracts</code> ingestion hasn't run).
        Matching is by company name — subsidiaries with other names can be missed; set an override in{" "}
        <code className="text-xs">scoring.yaml</code>.
      </p>
    );
  }
  return (
    <div className="max-h-80 overflow-auto">
      <p className="mb-2 text-xs text-muted">
        Recipient names are shown so you can judge the name match. New awards worth a material share of market cap
        vote bullish in swing setups.
      </p>
      <table className="w-full text-sm">
        <thead className="sticky top-0 bg-surface">
          <tr className="border-b border-hairline text-left text-xs text-muted">
            <th className="py-1.5 pr-3 font-medium">Start</th>
            <th className="py-1.5 pr-3 font-medium">Amount</th>
            <th className="py-1.5 pr-3 font-medium">Agency</th>
            <th className="py-1.5 pr-3 font-medium">Recipient</th>
            <th className="py-1.5 font-medium">What</th>
          </tr>
        </thead>
        <tbody>
          {data.map((c) => (
            <tr key={c.award_id} className="border-b border-hairline align-top last:border-0">
              <td className="py-1.5 pr-3 tnum text-ink-2">{c.start_date ?? "—"}</td>
              <td className="py-1.5 pr-3 tnum font-medium">
                {c.url ? (
                  <a href={c.url} target="_blank" rel="noreferrer" className="hover:underline">
                    {money(c.amount)} ↗
                  </a>
                ) : (
                  money(c.amount)
                )}
              </td>
              <td className="py-1.5 pr-3 text-ink-2">{c.agency ?? "—"}</td>
              <td className="py-1.5 pr-3 text-xs text-ink-2">{c.recipient_name}</td>
              <td className="py-1.5 text-xs text-ink-2">{c.description}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
