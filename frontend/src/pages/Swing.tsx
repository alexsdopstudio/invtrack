import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import FilingItems from "../components/FilingItems";
import type {
  BacktestRun,
  Direction,
  Regime,
  SectorRow,
  SwingIdea,
  SwingReview,
  SwingSetup,
  SwingSignal,
  SwingStats,
} from "../api/types";

// ---------- formatting ----------

const pct = (v: number | null | undefined, signed = true) =>
  v === null || v === undefined ? "—" : `${signed && v > 0 ? "+" : ""}${(v * 100).toFixed(1)}%`;
const money = (v: number) => v.toLocaleString(undefined, { maximumFractionDigits: 0 });
const price = (v: number | null | undefined) => (v === null || v === undefined ? "—" : v.toFixed(2));
const rMult = (v: number | null | undefined) =>
  v === null || v === undefined ? "—" : `${v > 0 ? "+" : ""}${v.toFixed(2)}R`;
const signColor = (v: number | null | undefined) =>
  v === null || v === undefined || v === 0 ? undefined : v > 0 ? "var(--div-pos)" : "var(--div-neg)";

const SIDE_STYLE = {
  long: { color: "var(--div-pos)", icon: "▲", label: "LONG" },
  short: { color: "var(--div-neg)", icon: "▼", label: "SHORT" },
} as const;

const REGIME_STYLE: Record<Regime["regime"], { color: string; blurb: string }> = {
  favorable: { color: "var(--div-pos)", blurb: "Trend, breadth and volatility back the long side." },
  neutral: { color: "var(--muted)", blurb: "Mixed signals: both sides allowed at reduced size." },
  defensive: { color: "var(--div-neg)", blurb: "Market under stress: longs off, shorts allowed." },
  unknown: { color: "var(--muted)", blurb: "Not enough benchmark data: sizing as neutral." },
};

const DIR_MARK: Record<string, { icon: string; label: string; color?: string }> = {
  "1": { icon: "+", label: "supportive", color: "var(--div-pos)" },
  "-1": { icon: "−", label: "hostile", color: "var(--div-neg)" },
  "0": { icon: "=", label: "neutral" },
  null: { icon: "?", label: "missing data" },
};

const STANCE: Record<string, { icon: string; label: string; color?: string }> = {
  pro: { icon: "✓", label: "pro", color: "var(--delta-good)" },
  con: { icon: "✕", label: "con", color: "var(--div-neg)" },
  neutral: { icon: "·", label: "neutral" },
  missing: { icon: "?", label: "missing" },
};

const STATUS_LABEL: Record<string, string> = {
  idea: "Idea",
  already_open: "Already open",
  no_trend: "No clean trend",
  weak_support: "Weak support",
  regime_blocked: "Blocked by regime",
  earnings_blackout: "Earnings blackout",
  illiquid: "Illiquid",
  squeeze_risk: "Squeeze risk",
  data_quality: "Data error",
  too_small: "Size < 1 share",
  portfolio_full: "Risk cap reached",
  sector_full: "Sector limit",
  insufficient_history: "Short history",
  stale_prices: "Stale prices",
  no_atr: "No ATR",
};

const OUTCOME_LABEL: Record<string, string> = {
  open: "Open",
  target: "Target hit",
  stop: "Stopped",
  invalidated: "Invalidated",
  expired: "Time stop",
  skipped: "Not filled",
};

// ---------- building blocks ----------

function Section({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) {
  return (
    <section className="rounded-lg border border-hairline bg-surface p-4">
      <h2 className="text-sm font-semibold text-ink-2">{title}</h2>
      {hint && <p className="mt-0.5 mb-3 text-xs text-muted">{hint}</p>}
      {!hint && <div className="mb-3" />}
      {children}
    </section>
  );
}

function Provenance({ source, asOf }: { source: string; asOf: string | null }) {
  return (
    <span className="text-xs text-muted">
      {source}
      {asOf ? ` · ${asOf}` : ""}
    </span>
  );
}

function DirectionMark({ d }: { d: Direction }) {
  const m = DIR_MARK[String(d)];
  return (
    <span
      className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded border border-hairline text-xs font-semibold"
      style={{ color: m.color }}
      title={m.label}
      aria-label={m.label}
    >
      {m.icon}
    </span>
  );
}

function RegimeCard({ regime }: { regime: Regime }) {
  const style = REGIME_STYLE[regime.regime];
  const policy = (v: number) => (v <= 0 ? "off" : `×${v}`);
  return (
    <Section
      title="1 · Market regime"
      hint={`Price signals on ${regime.benchmark}, sector breadth and FRED macro each vote +1/0/−1. Average vote ≥ ${regime.thresholds.favorable_min_ratio} = favorable, ≤ ${regime.thresholds.defensive_max_ratio} = defensive; signals without data don't count. The regime sets how much risk each side may take.`}
    >
      <div className="mb-3 flex flex-wrap items-baseline gap-x-4 gap-y-1">
        <span className="text-2xl font-semibold capitalize" style={{ color: style.color }}>
          {regime.regime}
        </span>
        <span className="tnum text-sm text-ink-2">
          {regime.points > 0 ? "+" : ""}
          {regime.points} net over {regime.max_points} signals (avg {regime.ratio.toFixed(2)})
        </span>
        <span className="text-sm text-ink-2">
          Risk: <span className="font-medium text-ink">long {policy(regime.policy.long)}</span> ·{" "}
          <span className="font-medium text-ink">short {policy(regime.policy.short)}</span>
        </span>
        <span className="text-sm text-muted">{style.blurb}</span>
      </div>
      <ul className="flex flex-col gap-2">
        {regime.signals.map((s) => (
          <li key={s.id} className="flex items-start gap-2">
            <DirectionMark d={s.direction} />
            <div className="min-w-0">
              <span className="text-sm font-medium">{s.label}</span>
              <p className="text-sm text-ink-2">{s.detail}</p>
              <Provenance source={s.source} asOf={s.as_of} />
            </div>
          </li>
        ))}
      </ul>
    </Section>
  );
}

function SectorChart({ sectors }: { sectors: SectorRow[] }) {
  const ranked = sectors.filter((s) => s.rs !== null);
  const missing = sectors.filter((s) => s.rs === null);
  const max = Math.max(0.02, ...ranked.map((s) => Math.abs(s.rs ?? 0)));
  return (
    <Section
      title="2 · Sector strength vs the market"
      hint="Relative strength of each sector ETF vs the benchmark (average of 1-month and 3-month excess return). Top third leads, bottom third lags; a stock in a leading sector gets a supporting vote."
    >
      <div className="flex flex-col gap-1.5">
        {ranked.map((s) => {
          const w = (Math.abs(s.rs ?? 0) / max) * 50;
          const pos = (s.rs ?? 0) >= 0;
          return (
            <div key={s.etf} className="grid grid-cols-[9rem_1fr_4.5rem] items-center gap-2 text-sm sm:grid-cols-[13rem_1fr_9rem]">
              <span className="truncate">
                <span className="tnum text-muted">#{s.rank}</span> {s.sector}{" "}
                <span className="text-xs text-muted">{s.etf}</span>
              </span>
              <div className="relative h-4 rounded-sm bg-div-mid" title={`1m ${pct(s.excess_fast)}, 3m ${pct(s.excess_slow)}`}>
                <div className="absolute inset-y-0 left-1/2 w-px bg-baseline" />
                <div
                  className="absolute inset-y-0.5 rounded-sm"
                  style={{
                    background: pos ? "var(--div-pos)" : "var(--div-neg)",
                    left: pos ? "50%" : `${50 - w}%`,
                    width: `${w}%`,
                  }}
                />
              </div>
              <span className="tnum text-right text-xs">
                <span style={{ color: signColor(s.rs) }}>{pct(s.rs)}</span>
                <span className="ml-1 hidden text-muted sm:inline">
                  {s.status !== "neutral" ? s.status : ""}
                  {s.above_ma50 === false ? " · <50d" : ""}
                </span>
              </span>
            </div>
          );
        })}
      </div>
      {missing.length > 0 && (
        <p className="mt-2 text-xs text-muted">
          No price history yet: {missing.map((s) => s.etf).join(", ")} (run ingestion).
        </p>
      )}
    </Section>
  );
}

function SignalRow({ s }: { s: SwingSignal }) {
  const st = STANCE[s.stance ?? "missing"];
  return (
    <li className="flex items-start gap-2 border-b border-hairline py-1.5 last:border-0">
      <span className="w-20 shrink-0 whitespace-nowrap text-xs font-semibold uppercase" style={{ color: st.color }}>
        {st.icon} {st.label}
      </span>
      <div className="min-w-0">
        <span className="text-sm">
          <span className="text-xs uppercase tracking-wide text-muted">{s.category}</span>{" "}
          <span className="font-medium">{s.label}</span>
        </span>
        <p className="text-sm text-ink-2">{s.detail}</p>
        <Provenance source={s.source} asOf={s.as_of} />
      </div>
    </li>
  );
}

function Level({ label, value, sub, color }: { label: string; value: string; sub?: string; color?: string }) {
  return (
    <div className="rounded-md border border-hairline px-3 py-2">
      <div className="text-xs text-muted">{label}</div>
      <div className="tnum text-base font-semibold" style={{ color }}>
        {value}
      </div>
      {sub && <div className="tnum text-xs text-ink-2">{sub}</div>}
    </div>
  );
}

function IdeaCard({ idea }: { idea: SwingIdea }) {
  const side = SIDE_STYLE[idea.side];
  const o = idea.outcome;
  const pctFrom = (p: number) => pct(p / idea.entry - 1);
  const sizing = idea.plan.sizing;
  return (
    <article className="rounded-lg border border-hairline p-4">
      <header className="mb-3 flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <span className="text-sm font-bold" style={{ color: side.color }}>
          {side.icon} {side.label}
        </span>
        <Link to={`/ticker/${idea.ticker}`} className="text-lg font-semibold hover:underline">
          {idea.ticker}
        </Link>
        <span className="text-sm text-ink-2">
          {idea.created_on} · {idea.regime} regime · {idea.plan.support} pro / {idea.plan.against} con
        </span>
        {o && (
          <span className="ml-auto text-sm">
            <span className="text-ink-2">{OUTCOME_LABEL[o.status]}</span>{" "}
            <span className="tnum font-semibold" style={{ color: signColor(o.r_multiple) }}>
              {rMult(o.r_multiple)}
            </span>
            <span className="text-xs text-muted"> · {o.bars_held} sessions</span>
          </span>
        )}
      </header>

      <div className="mb-3 grid grid-cols-2 gap-2 sm:grid-cols-5">
        <Level
          label="Plan entry (last close)"
          value={price(idea.entry)}
          sub={o?.fill_price ? `filled ${price(o.fill_price)} next open` : undefined}
        />
        <Level label="Stop" value={price(idea.stop)} sub={pctFrom(idea.stop)} color="var(--div-neg)" />
        <Level label="Target" value={price(idea.target)} sub={pctFrom(idea.target)} color="var(--div-pos)" />
        <Level label="Reward : risk" value={`${idea.reward_risk.toFixed(1)} : 1`} />
        <Level
          label="Size"
          value={`${idea.shares} sh`}
          sub={`${money(idea.position_value)} · risk ${money(idea.risk_amount)}`}
        />
      </div>

      <details className="mb-3 text-xs text-ink-2">
        <summary className="cursor-pointer text-muted">How the size was computed</summary>
        <p className="mt-1 tnum">
          Account {money(Number(sizing.account_size))} × risk {pct(Number(sizing.risk_per_trade_pct), false)} ×
          regime ×{String(sizing.regime_multiplier)} × side ×{String(sizing.side_multiplier)} = budget{" "}
          {money(Number(sizing.risk_budget))}. Stop distance {String(sizing.stop_atr_multiple)} × ATR{" "}
          {price(idea.plan.inputs.atr)} = {price(idea.risk_per_share)}/share.
          {sizing.capped_by_max_position
            ? ` Capped at ${pct(Number(sizing.max_position_pct), false)} of the account.`
            : ""}{" "}
          {idea.plan.entry_note}
        </p>
      </details>

      <ul className="mb-3">
        {idea.signals.map((s) => (
          <SignalRow key={s.category} s={s} />
        ))}
      </ul>

      {idea.warnings.length > 0 && (
        <ul className="mb-2 flex flex-col gap-1">
          {idea.warnings.map((w) => (
            <li key={w.id} className="text-sm">
              <span aria-hidden>⚠️</span> <span className="font-medium">{w.label}</span>{" "}
              <span className="text-ink-2">— {w.detail}</span>
            </li>
          ))}
        </ul>
      )}
      {idea.missing.length > 0 && (
        <p className="mb-2 text-sm text-ink-2">
          <span className="font-medium">Missing data:</span> {idea.missing.join(", ")} (not counted either way).
        </p>
      )}
      <p className="text-sm">
        <span className="font-medium">Invalidation:</span>{" "}
        <span className="text-ink-2">{idea.invalidation}</span>
      </p>
    </article>
  );
}

function SetupsTable({ setups }: { setups: SwingSetup[] }) {
  const rows = [...setups].sort((a, b) => (a.status === "idea" ? -1 : 0) - (b.status === "idea" ? -1 : 0));
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-hairline text-left text-xs text-muted">
            <th className="py-2 pr-4 font-medium">Ticker</th>
            <th className="py-2 pr-4 font-medium">Side</th>
            <th className="py-2 pr-4 font-medium">Pro / con</th>
            <th className="py-2 pr-4 font-medium">Status</th>
            <th className="py-2 font-medium">Why</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((s) => (
            <tr key={s.ticker} className="border-b border-hairline align-top last:border-0">
              <td className="py-2 pr-4 font-medium">
                <Link to={`/ticker/${s.ticker}`} className="hover:underline">
                  {s.ticker}
                </Link>
              </td>
              <td className="py-2 pr-4" style={{ color: s.side ? SIDE_STYLE[s.side].color : undefined }}>
                {s.side ? `${SIDE_STYLE[s.side].icon} ${s.side}` : "—"}
              </td>
              <td className="py-2 pr-4 tnum text-ink-2">
                {s.support !== null ? `${s.support} / ${s.against}` : "—"}
              </td>
              <td className="py-2 pr-4 whitespace-nowrap">{STATUS_LABEL[s.status] ?? s.status}</td>
              <td className="py-2 text-ink-2">{s.reason ?? "Meets every rule."}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function StatsRow({ label, s }: { label: string; s: SwingStats }) {
  return (
    <tr className="border-b border-hairline last:border-0">
      <td className="py-1.5 pr-4 capitalize">{label}</td>
      <td className="py-1.5 pr-4 tnum text-ink-2">{s.n}</td>
      <td className="py-1.5 pr-4 tnum text-ink-2">{pct(s.hit_rate, false)}</td>
      <td className="py-1.5 pr-4 tnum font-medium" style={{ color: signColor(s.avg_r) }}>
        {rMult(s.avg_r)}
      </td>
      <td className="py-1.5 tnum" style={{ color: signColor(s.total_r) }}>
        {rMult(s.total_r)}
      </td>
    </tr>
  );
}

function StatsTable({ groups }: { groups: [string, SwingStats][] }) {
  return (
    <table className="w-full text-sm">
      <thead>
        <tr className="border-b border-hairline text-left text-xs text-muted">
          <th className="py-1.5 pr-4 font-medium">Group</th>
          <th className="py-1.5 pr-4 font-medium">Trades</th>
          <th className="py-1.5 pr-4 font-medium">Win rate</th>
          <th className="py-1.5 pr-4 font-medium">Avg</th>
          <th className="py-1.5 font-medium">Total</th>
        </tr>
      </thead>
      <tbody>
        {groups.map(([k, s]) => (
          <StatsRow key={k} label={k} s={s} />
        ))}
      </tbody>
    </table>
  );
}

function ReviewSection({ review, closed }: { review: SwingReview; closed: SwingIdea[] }) {
  const o = review.overall;
  if (o.n === 0) {
    return (
      <Section title="5 · Review: how the rules performed">
        <p className="text-sm text-ink-2">
          No closed ideas yet. Ideas close at the stop, the target, a close through the 50-day average, or the
          time stop — this section fills in by itself as the daily refresh runs.
        </p>
      </Section>
    );
  }
  return (
    <Section
      title="5 · Review: how the rules performed"
      hint="Every closed idea, measured in R (1R = the risk actually taken: next session's open to the stop), net of slippage and commissions from scoring.yaml. Ideas whose next open was already past the stop or target are 'not filled' and left out. Expectancy = average R per trade; positive means the rules made money on this sample. Small samples are noise — judge after dozens of trades, then tune scoring.yaml."
    >
      <div className="mb-4 grid grid-cols-2 gap-2 sm:grid-cols-6">
        <Level
          label="Closed trades"
          value={String(o.n)}
          sub={review.skipped ? `+${review.skipped} not filled` : undefined}
        />
        <Level label="Win rate" value={pct(o.hit_rate, false)} />
        <Level label="Expectancy" value={rMult(o.avg_r)} color={signColor(o.avg_r)} />
        <Level label="Total" value={rMult(o.total_r)} color={signColor(o.total_r)} />
        <Level label="Avg win / loss" value={`${rMult(o.avg_win_r)} / ${rMult(o.avg_loss_r)}`} />
        <Level label="Worst excursion" value={rMult(o.worst_mae_r)} />
      </div>
      <div className="grid gap-4 md:grid-cols-3">
        <div>
          <h3 className="mb-1 text-xs font-semibold text-ink-2">By side</h3>
          <StatsTable groups={Object.entries(review.by_side)} />
        </div>
        <div>
          <h3 className="mb-1 text-xs font-semibold text-ink-2">By regime at entry</h3>
          <StatsTable groups={Object.entries(review.by_regime)} />
        </div>
        <div>
          <h3 className="mb-1 text-xs font-semibold text-ink-2">By exit</h3>
          <StatsTable groups={Object.entries(review.by_exit).map(([k, v]) => [OUTCOME_LABEL[k] ?? k, v])} />
        </div>
      </div>
      <h3 className="mt-4 mb-1 text-xs font-semibold text-ink-2">
        Which signal categories helped — average R when the category supported the trade vs when it didn't
      </h3>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-hairline text-left text-xs text-muted">
              <th className="py-1.5 pr-4 font-medium">Category</th>
              <th className="py-1.5 pr-4 font-medium">Supported (n)</th>
              <th className="py-1.5 pr-4 font-medium">Avg R when supported</th>
              <th className="py-1.5 pr-4 font-medium">Not supported (n)</th>
              <th className="py-1.5 font-medium">Avg R otherwise</th>
            </tr>
          </thead>
          <tbody>
            {Object.entries(review.by_category).map(([cat, c]) => (
              <tr key={cat} className="border-b border-hairline last:border-0">
                <td className="py-1.5 pr-4 capitalize">{cat}</td>
                <td className="py-1.5 pr-4 tnum text-ink-2">{c.supported.n}</td>
                <td className="py-1.5 pr-4 tnum font-medium" style={{ color: signColor(c.supported.avg_r) }}>
                  {rMult(c.supported.avg_r)}
                </td>
                <td className="py-1.5 pr-4 tnum text-ink-2">{c.not_supported.n}</td>
                <td className="py-1.5 tnum" style={{ color: signColor(c.not_supported.avg_r) }}>
                  {rMult(c.not_supported.avg_r)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {closed.length > 0 && (
        <>
          <h3 className="mt-4 mb-1 text-xs font-semibold text-ink-2">Closed ideas</h3>
          <div className="max-h-80 overflow-auto">
            <table className="w-full text-sm">
              <thead className="sticky top-0 bg-surface">
                <tr className="border-b border-hairline text-left text-xs text-muted">
                  <th className="py-1.5 pr-3 font-medium">Opened</th>
                  <th className="py-1.5 pr-3 font-medium">Ticker</th>
                  <th className="py-1.5 pr-3 font-medium">Side</th>
                  <th className="py-1.5 pr-3 font-medium">Entry → exit</th>
                  <th className="py-1.5 pr-3 font-medium">Exit</th>
                  <th className="py-1.5 pr-3 font-medium">Result</th>
                  <th className="py-1.5 font-medium">Best / worst</th>
                </tr>
              </thead>
              <tbody>
                {closed.map((i) => (
                  <tr key={i.id} className="border-b border-hairline last:border-0">
                    <td className="py-1.5 pr-3 tnum text-ink-2">{i.created_on}</td>
                    <td className="py-1.5 pr-3 font-medium">{i.ticker}</td>
                    <td className="py-1.5 pr-3" style={{ color: SIDE_STYLE[i.side].color }}>
                      {SIDE_STYLE[i.side].icon} {i.side}
                    </td>
                    <td className="py-1.5 pr-3 tnum text-ink-2">
                      {price(i.outcome?.fill_price ?? i.entry)} → {price(i.outcome?.exit_price)}
                    </td>
                    <td className="py-1.5 pr-3 text-ink-2">
                      {OUTCOME_LABEL[i.outcome?.status ?? "open"]} {i.outcome?.exit_date}
                    </td>
                    <td className="py-1.5 pr-3 tnum font-medium" style={{ color: signColor(i.outcome?.r_multiple) }}>
                      {rMult(i.outcome?.r_multiple)}
                    </td>
                    <td className="py-1.5 tnum text-xs text-ink-2">
                      {rMult(i.outcome?.mfe_r)} / {rMult(i.outcome?.mae_r)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </Section>
  );
}

const UNIVERSE_LABEL: Record<BacktestRun["universe_source"], string> = {
  universe_file: "fixed universe file",
  targets: "watchlist + discovery (selection bias)",
  explicit: "explicit list",
};

function EquityCurve({ points }: { points: { date: string; equity_r: number }[] }) {
  if (points.length < 2) return null;
  const w = 600, h = 120, pad = 4;
  const ys = points.map((p) => p.equity_r);
  const lo = Math.min(0, ...ys), hi = Math.max(0, ...ys);
  const span = hi - lo || 1;
  const x = (i: number) => pad + (i / (points.length - 1)) * (w - 2 * pad);
  const y = (v: number) => h - pad - ((v - lo) / span) * (h - 2 * pad);
  const d = points.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p.equity_r).toFixed(1)}`).join(" ");
  const last = ys[ys.length - 1];
  return (
    <figure className="mb-3">
      <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" className="h-28 w-full" role="img" aria-label={`Cumulative R, ending at ${rMult(last)}`}>
        <line x1={pad} x2={w - pad} y1={y(0)} y2={y(0)} stroke="var(--hairline)" strokeDasharray="3 3" vectorEffect="non-scaling-stroke" />
        <path d={d} fill="none" stroke={last >= 0 ? "var(--div-pos)" : "var(--div-neg)"} strokeWidth={2} vectorEffect="non-scaling-stroke" />
      </svg>
      <figcaption className="text-xs text-muted">
        Cumulative R by exit date, {points[0].date} → {points[points.length - 1].date} (dashed line = 0R).
      </figcaption>
    </figure>
  );
}

function BacktestSection() {
  const qc = useQueryClient();
  const [years, setYears] = useState(5);
  const { data: bt } = useQuery({ queryKey: ["backtest"], queryFn: api.latestBacktest });
  const run = useMutation({
    mutationFn: () => api.runBacktest(years),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["backtest"] }),
  });
  const s = bt?.summary;
  const o = s?.overall;
  const years_ = s ? Object.keys(s.coverage) : [];
  const cats = s ? Object.keys(s.by_category) : [];
  return (
    <Section
      title="6 · Backtest: the same rules on past sessions"
      hint="Replays the rules day by day, point-in-time, with next-open fills and costs — in memory, never mixed with live ideas. It answers 'would these rules have made money?' with years of evidence instead of waiting for live trades. Past results of mechanical rules are not a forecast."
    >
      <div className="mb-3 flex flex-wrap items-center gap-2 text-sm">
        <label className="text-ink-2">
          Years{" "}
          <select
            value={years}
            onChange={(e) => setYears(Number(e.target.value))}
            className="rounded border border-hairline bg-surface px-1 py-0.5"
          >
            {[1, 2, 3, 5, 10].map((y) => (
              <option key={y} value={y}>
                {y}
              </option>
            ))}
          </select>
        </label>
        <button
          onClick={() => run.mutate()}
          disabled={run.isPending}
          className="rounded border border-hairline px-3 py-1 hover:bg-hairline disabled:opacity-50"
        >
          {run.isPending ? "Running… (can take a minute)" : "Run backtest"}
        </button>
        {run.isError && <span className="text-xs" style={{ color: "var(--div-neg)" }}>⛔ {String(run.error)}</span>}
      </div>
      {!bt || !s || !o ? (
        <p className="text-sm text-ink-2">
          No backtest yet. Ingest prices first (5 years by default), ideally with UNIVERSE_FILE set to a fixed list
          such as the S&P 500, then run it here or with <code className="text-xs">python -m app.cli backtest</code>.
        </p>
      ) : (
        <>
          <p className="mb-2 text-xs text-muted">
            Run #{bt.id}: {bt.start} → {bt.end} · {s.sessions} sessions · {bt.universe_size} tickers (
            {UNIVERSE_LABEL[bt.universe_source]})
          </p>
          <div className="mb-3 grid grid-cols-2 gap-2 sm:grid-cols-6">
            <Level label="Trades" value={String(o.n)} sub={s.skipped ? `+${s.skipped} not filled` : undefined} />
            <Level label="Win rate" value={pct(o.hit_rate, false)} />
            <Level label="Expectancy" value={rMult(o.avg_r)} color={signColor(o.avg_r)} />
            <Level label="Total" value={rMult(o.total_r)} color={signColor(o.total_r)} />
            <Level label="Avg win / loss" value={`${rMult(o.avg_win_r)} / ${rMult(o.avg_loss_r)}`} />
            <Level label="Max drawdown" value={rMult(o.max_drawdown_r)} color="var(--div-neg)" />
          </div>
          <EquityCurve points={s.equity_curve} />
          <div className="grid gap-4 md:grid-cols-3">
            <div>
              <h3 className="mb-1 text-xs font-semibold text-ink-2">By year (consistency)</h3>
              <StatsTable groups={Object.entries(s.by_year)} />
            </div>
            <div>
              <h3 className="mb-1 text-xs font-semibold text-ink-2">By regime at entry</h3>
              <StatsTable groups={Object.entries(s.by_regime)} />
            </div>
            <div>
              <h3 className="mb-1 text-xs font-semibold text-ink-2">By side</h3>
              <StatsTable groups={Object.entries(s.by_side)} />
            </div>
          </div>
          <h3 className="mt-4 mb-1 text-xs font-semibold text-ink-2">
            Does each category help? Average R when it supported the trade vs when it didn't
          </h3>
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-hairline text-left text-xs text-muted">
                <th className="py-1.5 pr-4 font-medium">Category</th>
                <th className="py-1.5 pr-4 font-medium">Supported (n · avg)</th>
                <th className="py-1.5 pr-4 font-medium">Not supported (n · avg)</th>
                <th className="py-1.5 font-medium">Data coverage by year</th>
              </tr>
            </thead>
            <tbody>
              {cats.map((c) => (
                <tr key={c} className="border-b border-hairline last:border-0">
                  <td className="py-1.5 pr-4">{c}</td>
                  <td className="py-1.5 pr-4 tnum">
                    {s.by_category[c].supported.n} ·{" "}
                    <span style={{ color: signColor(s.by_category[c].supported.avg_r) }}>
                      {rMult(s.by_category[c].supported.avg_r)}
                    </span>
                  </td>
                  <td className="py-1.5 pr-4 tnum">
                    {s.by_category[c].not_supported.n} ·{" "}
                    <span style={{ color: signColor(s.by_category[c].not_supported.avg_r) }}>
                      {rMult(s.by_category[c].not_supported.avg_r)}
                    </span>
                  </td>
                  <td className="py-1.5 text-xs text-ink-2 tnum">
                    {years_.map((y) => `${y}: ${pct(s.coverage[y][c], false)}`).join(" · ")}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <ul className="mt-3 list-disc pl-5 text-xs text-ink-2">
            {s.notes.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
        </>
      )}
    </Section>
  );
}

function BriefArchive() {
  const { data: rows } = useQuery({ queryKey: ["swing-briefs"], queryFn: api.archivedBriefs });
  const [selected, setSelected] = useState<string | null>(null);
  const asOf = selected ?? rows?.[0]?.as_of ?? null;
  const { data: brief } = useQuery({
    queryKey: ["swing-brief-archived", asOf],
    queryFn: () => api.archivedBrief(asOf as string),
    enabled: asOf !== null,
  });
  return (
    <Section
      title="Archive: past briefs & Obsidian vault"
      hint="Each day's brief is frozen as it was written. The vault export turns briefs, ideas and per-ticker hubs into linked markdown notes for Obsidian."
    >
      <div className="mb-3 flex flex-wrap items-center gap-2">
        {rows && rows.length > 0 ? (
          <select
            className="rounded-md border border-hairline bg-surface px-2 py-1.5 text-sm"
            value={asOf ?? ""}
            onChange={(e) => setSelected(e.target.value)}
          >
            {rows.map((r) => (
              <option key={r.as_of} value={r.as_of}>
                {r.as_of} · {r.regime} · {r.new_ideas} new
              </option>
            ))}
          </select>
        ) : (
          <span className="text-sm text-ink-2">No archived briefs yet — one is saved after every daily run.</span>
        )}
        <a
          href="/api/swing/vault.zip"
          className="ml-auto rounded-md border border-hairline px-3 py-1.5 text-sm hover:bg-div-mid"
        >
          Download Obsidian vault (.zip)
        </a>
      </div>
      {brief && (
        <pre className="max-h-96 overflow-auto whitespace-pre-wrap rounded-md border border-hairline bg-page p-3 text-xs text-ink-2">
          {brief.markdown}
        </pre>
      )}
    </Section>
  );
}

// ---------- page ----------

export default function SwingPage() {
  const qc = useQueryClient();
  const { data: brief, error } = useQuery({ queryKey: ["swing-brief"], queryFn: api.swingBrief });
  const { data: review } = useQuery({ queryKey: ["swing-review"], queryFn: api.swingReview });
  const { data: closed } = useQuery({ queryKey: ["swing-closed"], queryFn: () => api.swingIdeas("closed") });
  const [copied, setCopied] = useState(false);
  const run = useMutation({
    mutationFn: api.swingRun,
    onSuccess: () => {
      for (const k of ["swing-brief", "swing-review", "swing-closed", "swing-briefs", "swing-brief-archived"]) qc.invalidateQueries({ queryKey: [k] });
    },
  });

  if (error) return <p className="text-sm text-ink-2">Could not load the swing brief: {String(error)}</p>;
  if (!brief) return <p className="text-sm text-muted">Loading the swing brief…</p>;

  const copy = async () => {
    await navigator.clipboard.writeText(brief.markdown);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };
  const rules = brief.rules;
  const newIds = new Set(brief.new_ideas.map((i) => i.id));
  const openNotNew = brief.open_ideas.filter((i) => !newIds.has(i.id));

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-start gap-3">
        <div className="max-w-3xl">
          <h1 className="text-2xl font-semibold">Swing desk</h1>
          <p className="mt-1 text-sm text-ink-2">
            After-close brief for <span className="font-medium text-ink">{brief.as_of}</span>: a funnel from the
            market regime, through sector strength, down to trade plans for days-to-weeks swings, long and
            short. Levels and sizes are computed mechanically from your rules (risk{" "}
            {pct(rules.risk_per_trade_pct, false)} of {money(rules.account_size)} per trade, stop{" "}
            {rules.stop_atr_multiple}× ATR, target {rules.target_r_multiple}R, time stop {rules.max_holding_days}{" "}
            sessions) — change them in <code className="text-xs">scoring.yaml</code>. End-of-day data: plans
            are references for the next session, not orders.
          </p>
        </div>
        <div className="ml-auto flex gap-2">
          <button
            onClick={() => run.mutate()}
            disabled={run.isPending}
            className="rounded-md border border-hairline px-3 py-1.5 text-sm hover:bg-div-mid disabled:opacity-50"
          >
            {run.isPending ? "Running…" : "Re-run now"}
          </button>
          <button onClick={copy} className="rounded-md border border-hairline px-3 py-1.5 text-sm hover:bg-div-mid">
            {copied ? "Copied" : "Copy brief (markdown)"}
          </button>
        </div>
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <RegimeCard regime={brief.regime} />
        <SectorChart sectors={brief.sectors} />
      </div>

      <Section title="Events in the next 5 sessions" hint="Earnings inside a holding window can gap a stock through its stop.">
        {brief.events.length === 0 ? (
          <p className="text-sm text-ink-2">No earnings on record for tracked tickers.</p>
        ) : (
          <ul className="flex flex-wrap gap-2">
            {brief.events.map((e) => (
              <li key={`${e.ticker}-${e.date}`} className="rounded-md border border-hairline px-3 py-1.5 text-sm">
                <span className="tnum font-medium">{e.date}</span> · {e.label}{" "}
                <span className="text-xs text-muted">({e.source})</span>
              </li>
            ))}
          </ul>
        )}
      </Section>

      <Section
        title="8-K filed in the last 7 days"
        hint="Fresh catalysts from SEC EDGAR. Red-flag items vote against longs in the setups; earnings releases vote in the direction of the price reaction."
      >
        {brief.recent_filings.length === 0 ? (
          <p className="text-sm text-ink-2">No 8-K filed by tracked tickers this week.</p>
        ) : (
          <ul className="flex flex-col gap-1.5">
            {brief.recent_filings.map((f, i) => (
              <li key={`${f.ticker}-${f.date}-${i}`} className="flex flex-wrap items-baseline gap-2 text-sm">
                <span className="tnum text-ink-2">{f.date}</span>
                <Link to={`/ticker/${f.ticker}`} className="font-medium hover:underline">
                  {f.ticker}
                </Link>
                <FilingItems items={f.items} />
              </li>
            ))}
          </ul>
        )}
      </Section>

      <Section
        title="3 · New ideas today"
        hint="A setup becomes an idea when the trend is clean, enough categories support it, the regime allows that side, liquidity is adequate and no rule blocks it. Each signal shows its source and date."
      >
        {brief.new_ideas.length === 0 ? (
          <p className="text-sm text-ink-2">
            No new ideas on {brief.as_of}. The table below shows why each tracked ticker didn't qualify.
          </p>
        ) : (
          <div className="flex flex-col gap-3">
            {brief.new_ideas.map((i) => (
              <IdeaCard key={i.id} idea={i} />
            ))}
          </div>
        )}
      </Section>

      <Section
        title="4 · Open ideas"
        hint="Marked to the last close in R. They close automatically at the stop, the target, a close through the 50-day average (invalidation) or the time stop."
      >
        {openNotNew.length === 0 ? (
          <p className="text-sm text-ink-2">No other open ideas.</p>
        ) : (
          <div className="flex flex-col gap-3">
            {openNotNew.map((i) => (
              <IdeaCard key={i.id} idea={i} />
            ))}
          </div>
        )}
      </Section>

      <Section title="Every tracked ticker, and why it is or isn't an idea">
        <SetupsTable setups={brief.setups} />
      </Section>

      {review && <ReviewSection review={review} closed={closed ?? []} />}

      <BacktestSection />
      <BriefArchive />
    </div>
  );
}
