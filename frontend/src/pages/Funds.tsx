import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import FundChangeTag, { money, shareDelta } from "../components/FundChange";

export default function FundsPage() {
  const { data, isLoading } = useQuery({ queryKey: ["funds"], queryFn: api.funds });
  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold">Funds — what tracked managers hold</h1>
        <p className="mt-1 max-w-3xl text-sm text-ink-2">
          Latest 13F-HR of each fund in <code className="text-xs">funds.tracked</code> (scoring.yaml), compared with the
          previous quarter. 13Fs show long US equity positions at quarter end and are filed up to 45 days later, so
          they say what a manager believed weeks ago — useful context about conviction, never a timing signal. Issuers
          are matched to tickers by exact company name; unmatched ones show the filed name.
        </p>
      </div>
      {isLoading && <p className="text-sm text-ink-2">Loading…</p>}
      {data && data.length === 0 && (
        <p className="text-sm text-ink-2">
          No 13F data yet — run <code className="text-xs">python -m app.cli ingest funds</code>.
        </p>
      )}
      {data?.map((f) => {
        const changed = f.positions.filter((p) => p.change !== "held");
        return (
          <section key={f.fund_cik} className="rounded-lg border border-hairline bg-surface p-4">
            <div className="flex flex-wrap items-baseline gap-x-3">
              <h2 className="font-semibold">{f.fund_name}</h2>
              <span className="text-sm text-ink-2 tnum">
                Q-end {f.period} · filed {f.filing_date} · {money(f.total_value)} reported
                {f.prev_period ? ` · vs ${f.prev_period}` : " · no previous quarter to compare"}
              </span>
            </div>
            <p className="mt-1 text-xs text-muted">
              {changed.length} position changes · {f.positions.length} positions
            </p>
            <div className="mt-2 max-h-96 overflow-auto">
              <table className="w-full text-sm">
                <thead className="sticky top-0 bg-surface">
                  <tr className="border-b border-hairline text-left text-xs text-muted">
                    <th className="py-1.5 pr-3 font-medium">Stock</th>
                    <th className="py-1.5 pr-3 font-medium">Change</th>
                    <th className="py-1.5 pr-3 text-right font-medium">Value</th>
                    <th className="py-1.5 text-right font-medium">% of fund</th>
                  </tr>
                </thead>
                <tbody>
                  {f.positions.map((p) => (
                    <tr key={p.cusip} className="border-b border-hairline last:border-0">
                      <td className="py-1.5 pr-3">
                        {p.ticker ? (
                          <Link to={`/ticker/${p.ticker}`} className="font-medium hover:underline">
                            {p.ticker}
                          </Link>
                        ) : null}{" "}
                        <span className="text-xs text-ink-2">{p.issuer}</span>
                      </td>
                      <td className="py-1.5 pr-3">
                        <FundChangeTag change={p.change} />{" "}
                        <span className="text-xs text-muted">{shareDelta(p.shares, p.prev_shares)}</span>
                      </td>
                      <td className="py-1.5 pr-3 text-right tnum">{money(p.value)}</td>
                      <td className="py-1.5 text-right tnum">{(p.weight * 100).toFixed(1)}%</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {f.options.length > 0 && (
              <p className="mt-2 text-xs text-muted">
                Also reports options: {f.options.map((o) => `${o.ticker ?? o.issuer} ${o.put_call}`).join(", ")}
              </p>
            )}
          </section>
        );
      })}
    </div>
  );
}
