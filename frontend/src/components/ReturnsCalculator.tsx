import { useState } from "react";
import type { PriceStats } from "../api/types";

function money(v: number): string {
  return v.toLocaleString(undefined, { style: "currency", currency: "USD", maximumFractionDigits: 0 });
}

// "Given a budget and a timeframe, what could this become?" The base case does
// NOT extrapolate the stock's own past return (the classic mistake: whatever
// rose most shows the richest projection). It assumes the stock merely grows
// like the market has over the ingested history, and spreads that by the
// stock's own volatility (lognormal, ±1 band). The stock's last year repeated
// is shown separately, labelled as the least reliable scenario.
export default function ReturnsCalculator({
  stats,
  bench,
}: {
  stats: PriceStats | null;
  bench?: PriceStats | null;
}) {
  const [budget, setBudget] = useState(1000);
  const [years, setYears] = useState(3);

  if (!stats) {
    return (
      <p className="text-sm text-muted">
        Needs at least ~3 months of price history — hit “Refresh data” on the dashboard first.
      </p>
    );
  }

  const marketRate = bench ? bench.cagr_full : 0;
  const mu = Math.log(1 + marketRate);
  const sigma = stats.annual_vol;
  const base = budget * Math.exp(mu * years);
  const low = budget * Math.exp(mu * years - sigma * Math.sqrt(years));
  const high = budget * Math.exp(mu * years + sigma * Math.sqrt(years));
  const extrapolated = budget * Math.exp(Math.log(1 + stats.cagr_1y) * years);
  const drawdownValue = budget * (1 + stats.max_drawdown);
  const baseSub = bench
    ? `grows like the market (${bench.ticker} ${(marketRate * 100).toFixed(1)}%/yr over ${bench.full_years}y)`
    : "no growth assumed (benchmark history missing)";

  const scenarios: { label: string; sub: string; value: number; color: string }[] = [
    { label: "Pessimistic", sub: "base minus one band of this stock’s volatility", value: low, color: "var(--div-neg)" },
    { label: "Base", sub: baseSub, value: base, color: "var(--baseline)" },
    { label: "Optimistic", sub: "base plus one band of this stock’s volatility", value: high, color: "var(--div-pos)" },
  ];

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end gap-6">
        <label className="flex flex-col gap-1 text-sm">
          <span className="text-xs text-muted">Budget</span>
          <div className="flex items-center gap-1">
            <span className="text-ink-2">$</span>
            <input
              type="number"
              min={1}
              step={100}
              value={budget}
              onChange={(e) => setBudget(Math.max(1, Number(e.target.value) || 0))}
              className="w-32 rounded-md border border-hairline bg-surface px-2 py-1.5 tnum outline-none focus:border-baseline"
            />
          </div>
        </label>
        <label className="flex min-w-48 flex-1 flex-col gap-1 text-sm sm:max-w-xs">
          <span className="text-xs text-muted">
            Timeframe: <span className="font-medium text-ink tnum">{years} year{years > 1 ? "s" : ""}</span>
          </span>
          <input
            type="range"
            min={1}
            max={10}
            step={1}
            value={years}
            onChange={(e) => setYears(Number(e.target.value))}
            className="accent-[var(--series-1)]"
          />
        </label>
      </div>

      <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
        {scenarios.map((s) => (
          <div key={s.label} className="rounded-md border border-hairline p-3">
            <div className="flex items-center gap-1.5 text-xs text-muted">
              <span aria-hidden className="h-2 w-2 rounded-full" style={{ background: s.color }} />
              {s.label}
            </div>
            <div className="mt-0.5 text-xl font-semibold tnum">{money(s.value)}</div>
            <div className="mt-0.5 text-xs text-ink-2">{s.sub}</div>
          </div>
        ))}
      </div>

      <div className="rounded-md border border-hairline p-3 text-sm text-ink-2">
        <span className="font-medium text-ink">If this stock’s last year repeated</span> (
        {(stats.cagr_1y * 100).toFixed(1)}%/yr):{" "}
        <span className="tnum font-medium text-ink">{money(extrapolated)}</span> — the least reliable
        scenario: past returns of a single stock are a poor guide to its future ones.
      </div>

      {bench && (
        <div className="rounded-md border border-hairline p-3 text-sm text-ink-2">
          <span className="font-medium text-ink">Market check:</span> over the past year this stock
          returned {(stats.cagr_1y * 100).toFixed(1)}% vs {(bench.cagr_1y * 100).toFixed(1)}% for{" "}
          {bench.ticker}
          {stats.cagr_1y < bench.cagr_1y ? (
            <>
              {" "}
              — over the past year this stock <span className="font-medium text-ink">lagged the
              market</span>, with more volatility. Any single-stock bet needs a reason to beat that
              boring alternative.
            </>
          ) : (
            <>
              {" "}
              — this stock beat it over the past year, but with{" "}
              {(stats.annual_vol / Math.max(bench.annual_vol, 0.01)).toFixed(1)}× the volatility.
              Past outperformance is the least reliable thing markets offer.
            </>
          )}
        </div>
      )}

      <div className="rounded-md border border-hairline p-3 text-sm text-ink-2">
        <span className="font-medium text-ink">Stomach check:</span> at the worst point of the last
        12 months this stock was down {(stats.max_drawdown * 100).toFixed(0)}% from its peak — your{" "}
        <span className="tnum">{money(budget)}</span> could have been worth{" "}
        <span className="tnum font-medium text-ink">{money(drawdownValue)}</span> on the way. Over the
        full {stats.full_years} years on record the worst fall was{" "}
        {(stats.max_drawdown_full * 100).toFixed(0)}%. Only invest what you can watch drop that far
        without selling in panic.
      </div>

      <p className="text-xs text-muted">
        Volatility from this stock’s last {stats.data_points} trading days (through {stats.last_date}):{" "}
        {(stats.annual_vol * 100).toFixed(0)}% annualized. The range shows how widely outcomes spread
        for a stock this volatile even if it only keeps pace with the market — an{" "}
        <span className="font-medium">illustration, not a forecast</span>. Not financial advice.
      </p>
    </div>
  );
}
