import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import FundChangeTag, { money, shareDelta } from "./FundChange";

export default function FundsPanel({ ticker }: { ticker: string }) {
  const { data } = useQuery({ queryKey: ["tickerFunds", ticker], queryFn: () => api.tickerFunds(ticker) });
  if (!data) return null;
  if (data.length === 0) {
    return (
      <p className="text-sm text-ink-2">
        None of your tracked funds report this stock in their latest 13F (or the <code className="text-xs">funds</code>{" "}
        ingestion hasn't run). Edit the fund list under <code className="text-xs">funds.tracked</code> in{" "}
        <code className="text-xs">scoring.yaml</code>. See all on the <Link to="/funds" className="underline">Funds</Link> page.
      </p>
    );
  }
  return (
    <div>
      <p className="mb-2 text-xs text-muted">
        Quarter-end long positions, public up to 45 days later — lagging context about conviction, not timing.
      </p>
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-hairline text-left text-xs text-muted">
            <th className="py-1.5 pr-3 font-medium">Fund</th>
            <th className="py-1.5 pr-3 font-medium">Quarter</th>
            <th className="py-1.5 pr-3 font-medium">Change</th>
            <th className="py-1.5 pr-3 text-right font-medium">Value</th>
            <th className="py-1.5 text-right font-medium">% of fund</th>
          </tr>
        </thead>
        <tbody>
          {data.map((f) => (
            <tr key={f.fund_cik} className="border-b border-hairline last:border-0">
              <td className="py-1.5 pr-3">{f.fund_name}</td>
              <td className="py-1.5 pr-3 tnum text-ink-2">
                {f.period} <span className="text-xs text-muted">(filed {f.filing_date})</span>
              </td>
              <td className="py-1.5 pr-3">
                <FundChangeTag change={f.change} />{" "}
                <span className="text-xs text-muted">{shareDelta(f.shares, f.prev_shares)}</span>
              </td>
              <td className="py-1.5 pr-3 text-right tnum">{money(f.value)}</td>
              <td className="py-1.5 text-right tnum">{(f.weight * 100).toFixed(1)}%</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
