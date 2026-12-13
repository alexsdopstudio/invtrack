import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import FilingItems from "./FilingItems";

export default function FilingsPanel({ ticker }: { ticker: string }) {
  const { data: filings } = useQuery({ queryKey: ["filings", ticker], queryFn: () => api.filings(ticker) });
  if (!filings) return null;
  if (filings.length === 0) {
    return (
      <p className="text-sm text-ink-2">
        No SEC filings ingested yet — run the <code className="text-xs">filings</code> ingestion.
      </p>
    );
  }
  return (
    <div className="max-h-80 overflow-auto">
      <table className="w-full text-sm">
        <thead className="sticky top-0 bg-surface">
          <tr className="border-b border-hairline text-left text-xs text-muted">
            <th className="py-1.5 pr-3 font-medium">Filed</th>
            <th className="py-1.5 pr-3 font-medium">Form</th>
            <th className="py-1.5 font-medium">What it says (8-K items)</th>
          </tr>
        </thead>
        <tbody>
          {filings.map((f) => (
            <tr key={f.accession_no} className="border-b border-hairline align-top last:border-0">
              <td className="py-1.5 pr-3 tnum text-ink-2">{f.filing_date}</td>
              <td className="py-1.5 pr-3 whitespace-nowrap">
                {f.url ? (
                  <a href={f.url} target="_blank" rel="noreferrer" className="hover:underline">
                    {f.form} ↗
                  </a>
                ) : (
                  f.form
                )}
              </td>
              <td className="py-1.5">
                {f.form.startsWith("8-K") ? (
                  <FilingItems items={f.items} />
                ) : (
                  <span className="text-ink-2">Periodic report</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
