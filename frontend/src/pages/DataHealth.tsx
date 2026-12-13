import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api } from "../api/client";

// State colors always pair with an icon + text label.
const STATUS = {
  ok: { icon: "✓", label: "OK", color: "var(--delta-good)" },
  warning: { icon: "⚠️", label: "Warning", color: "#fab219" },
  error: { icon: "⛔", label: "Error", color: "var(--div-neg)" },
} as const;

function StatusTag({ status }: { status: string }) {
  const s = STATUS[status as keyof typeof STATUS] ?? STATUS.warning;
  return (
    <span className="whitespace-nowrap text-xs font-semibold uppercase" style={{ color: s.color }}>
      {s.icon} {s.label}
    </span>
  );
}

function Section({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) {
  return (
    <section className="rounded-lg border border-hairline bg-surface p-4">
      <h2 className="text-sm font-semibold text-ink-2">{title}</h2>
      {hint && <p className="mt-0.5 text-xs text-muted">{hint}</p>}
      <div className="mt-3">{children}</div>
    </section>
  );
}

export default function DataHealthPage() {
  const { data } = useQuery({ queryKey: ["data-health"], queryFn: api.dataHealth });
  if (!data) return <p className="text-sm text-muted">Checking the data…</p>;
  const problems = data.tickers.filter((t) => t.status !== "ok");
  const clean = data.tickers.filter((t) => t.status === "ok");

  return (
    <div className="flex flex-col gap-4">
      <div className="max-w-3xl">
        <h1 className="text-2xl font-semibold">Data health</h1>
        <p className="mt-1 text-sm text-ink-2">
          Automatic checks on everything the signals are built from: broken bars, unadjusted splits, gaps,
          stale prices, macro series freshness, and the earnings calendar vs the 8-K that actually announced
          results. <span className="font-medium text-ink">Errors block a ticker from swing ideas</span>;
          warnings are shown so you can look twice. Market data as of {data.market_date ?? "—"}.
        </p>
      </div>

      <div className="grid grid-cols-3 gap-2 sm:max-w-md">
        {(["ok", "warning", "error"] as const).map((k) => (
          <div key={k} className="rounded-md border border-hairline bg-surface px-3 py-2">
            <StatusTag status={k} />
            <div className="tnum text-xl font-semibold">{data.summary[k]}</div>
          </div>
        ))}
      </div>

      <p className="max-w-3xl text-sm text-ink-2">
        {data.cross_check.tickers_checked > 0 ? (
          <>
            <span className="font-medium text-ink">Second-source check on:</span> {data.cross_check.tickers_checked}{" "}
            series compared day by day with Tiingo; closes differing by more than{" "}
            {(data.cross_check.max_diff * 100).toFixed(0)}% are flagged as “source disagreement”.
          </>
        ) : (
          <>
            <span className="font-medium text-ink">Second-source check off.</span> Set{" "}
            <code className="text-xs">TIINGO_API_KEY</code> (free tiingo.com account) in <code className="text-xs">.env</code>{" "}
            to compare every yfinance close with an independent feed.
          </>
        )}
      </p>

      <Section title="Price series with problems" hint="Tracked tickers plus the market series (benchmark and sector ETFs).">
        {problems.length === 0 ? (
          <p className="text-sm text-ink-2">No problems found in {data.tickers.length} price series.</p>
        ) : (
          <ul className="flex flex-col gap-2">
            {problems.map((t) => (
              <li key={t.ticker} className="rounded-md border border-hairline p-3">
                <div className="flex flex-wrap items-baseline gap-2">
                  <StatusTag status={t.status} />
                  {t.role === "tracked" ? (
                    <Link to={`/ticker/${t.ticker}`} className="font-medium hover:underline">
                      {t.ticker}
                    </Link>
                  ) : (
                    <span className="font-medium">{t.ticker}</span>
                  )}
                  <span className="text-xs text-muted">
                    {t.role} · last bar {t.last_bar ?? "none"}
                  </span>
                </div>
                <ul className="mt-1">
                  {t.issues.map((i, n) => (
                    <li key={n} className="text-sm text-ink-2">
                      <span style={{ color: STATUS[i.severity].color }}>{STATUS[i.severity].icon}</span>{" "}
                      {i.date && <span className="tnum">{i.date} · </span>}
                      {i.detail}
                    </li>
                  ))}
                </ul>
              </li>
            ))}
          </ul>
        )}
        {clean.length > 0 && (
          <p className="mt-3 text-xs text-muted">Clean: {clean.map((t) => t.ticker).join(", ")}</p>
        )}
      </Section>

      <div className="grid gap-4 md:grid-cols-2">
        <Section title="Macro series (FRED)" hint="Stale after 7 days without a new observation.">
          {data.macro.length === 0 ? (
            <p className="text-sm text-ink-2">No macro series ingested — run the macro ingestion.</p>
          ) : (
            <table className="w-full text-sm">
              <tbody>
                {data.macro.map((m) => (
                  <tr key={m.series_id} className="border-b border-hairline last:border-0">
                    <td className="py-1.5 pr-3 font-medium">{m.series_id}</td>
                    <td className="py-1.5 pr-3 tnum text-ink-2">{m.last_date}</td>
                    <td className="py-1.5">
                      <StatusTag status={m.status} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Section>
        <Section title="Last run of each ingestion source">
          {data.sources.length === 0 ? (
            <p className="text-sm text-ink-2">No ingestion has run yet.</p>
          ) : (
            <table className="w-full text-sm">
              <tbody>
                {data.sources.map((s) => (
                  <tr key={s.source} className="border-b border-hairline align-top last:border-0">
                    <td className="py-1.5 pr-3 font-medium">{s.source}</td>
                    <td className="py-1.5 pr-3">
                      <StatusTag status={s.status === "ok" ? "ok" : s.status === "error" ? "error" : "warning"} />
                    </td>
                    <td className="py-1.5 text-xs text-ink-2">
                      {new Date(s.started_at).toLocaleString()} · {s.rows_upserted} rows
                      {s.error && <div className="text-ink-2">{s.error}</div>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Section>
      </div>
    </div>
  );
}
