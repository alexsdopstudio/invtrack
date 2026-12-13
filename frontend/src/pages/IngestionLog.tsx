import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../api/client";
import type { IngestCell, IngestCellStatus, IngestHost } from "../api/types";

// State colors always pair with an icon + text label (never color alone).
const STATUS: Record<IngestCellStatus | "none", { icon: string; label: string; color: string; hint: string }> = {
  ok: { icon: "✓", label: "OK", color: "var(--delta-good)", hint: "every run worked and every call succeeded" },
  partial: {
    icon: "◐",
    label: "Partial",
    color: "#c98a00",
    hint: "the run worked, but some calls failed (e.g. a few tickers Yahoo did not answer)",
  },
  mixed: { icon: "⚠", label: "Mixed", color: "var(--div-neg)", hint: "some runs that day failed, others worked" },
  error: { icon: "⛔", label: "Failed", color: "var(--div-neg)", hint: "every run of this source failed that day" },
  running: { icon: "…", label: "Running", color: "var(--muted)", hint: "still running (or interrupted)" },
  none: { icon: "·", label: "Not run", color: "var(--muted)", hint: "no run that day" },
};

const RANGES = [7, 14, 30, 90];

function pct(ok: number, failed: number) {
  const n = ok + failed;
  return n ? `${((ok / n) * 100).toFixed(1)}%` : "—";
}

function Tile({ label, value, sub, color }: { label: string; value: string; sub?: string; color?: string }) {
  return (
    <div className="rounded-md border border-hairline bg-surface px-3 py-2">
      <div className="text-xs text-muted">{label}</div>
      <div className="tnum text-xl font-semibold" style={color ? { color } : undefined}>
        {value}
      </div>
      {sub && <div className="text-xs text-ink-2">{sub}</div>}
    </div>
  );
}

function StatusCodes({ statuses }: { statuses: Record<string, number> }) {
  return (
    <span className="flex flex-wrap gap-1">
      {Object.entries(statuses)
        .sort((a, b) => b[1] - a[1])
        .map(([code, n]) => {
          const good = code === "ok" || /^[23]\d\d$/.test(code);
          return (
            <span
              key={code}
              className="tnum rounded border border-hairline px-1 text-xs"
              style={{ color: good ? "var(--ink-2)" : "var(--div-neg)" }}
            >
              {code} × {n}
            </span>
          );
        })}
    </span>
  );
}

function HostTable({ hosts }: { hosts: IngestHost[] }) {
  if (hosts.length === 0)
    return <p className="text-sm text-muted">No calls recorded (runs before call tracking existed show no detail).</p>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[44rem] text-sm">
        <thead>
          <tr className="text-left text-xs text-muted">
            <th className="py-1 pr-3 font-medium">Host / provider</th>
            <th className="py-1 pr-3 text-right font-medium">OK</th>
            <th className="py-1 pr-3 text-right font-medium">Failed</th>
            <th className="py-1 pr-3 text-right font-medium">Success</th>
            <th className="py-1 pr-3 font-medium">Responses</th>
            <th className="py-1 font-medium">Sample errors</th>
          </tr>
        </thead>
        <tbody>
          {hosts.map((h) => (
            <tr key={h.host} className="border-t border-hairline align-top">
              <td className="py-1.5 pr-3 font-mono text-xs">{h.host}</td>
              <td className="tnum py-1.5 pr-3 text-right">{h.ok}</td>
              <td
                className="tnum py-1.5 pr-3 text-right font-semibold"
                style={{ color: h.failed ? "var(--div-neg)" : undefined }}
              >
                {h.failed}
              </td>
              <td className="tnum py-1.5 pr-3 text-right">{pct(h.ok, h.failed)}</td>
              <td className="py-1.5 pr-3">
                <StatusCodes statuses={h.statuses} />
              </td>
              <td className="min-w-[18rem] py-1.5 text-xs text-ink-2">
                {h.errors.length ? (
                  <ul className="flex flex-col gap-0.5">
                    {h.errors.map((e) => (
                      <li key={e} className="font-mono break-all">
                        {e}
                      </li>
                    ))}
                  </ul>
                ) : (
                  "—"
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function CellDetail({ cell, onClose }: { cell: IngestCell; onClose: () => void }) {
  const s = STATUS[cell.status];
  const { data: runs } = useQuery({
    queryKey: ["ingest-runs", cell.date, cell.source],
    queryFn: () => api.ingestRuns({ day: cell.date, source: cell.source, limit: 20 }),
  });
  return (
    <section className="rounded-lg border border-hairline bg-surface p-4">
      <div className="flex flex-wrap items-baseline gap-2">
        <h2 className="text-base font-semibold">
          {cell.source} · {cell.date}
        </h2>
        <span className="text-xs font-semibold uppercase" style={{ color: s.color }}>
          {s.icon} {s.label}
        </span>
        <span className="text-xs text-muted">— {s.hint}</span>
        <button onClick={onClose} className="ml-auto text-sm text-ink-2 hover:text-ink">
          Close ✕
        </button>
      </div>
      <p className="mt-1 text-sm text-ink-2">
        {cell.runs} run{cell.runs === 1 ? "" : "s"} ({cell.ok_runs} ok, {cell.error_runs} failed) · {cell.rows} rows
        written ·{" "}
        {cell.tracked ? (
          <>
            {cell.calls_ok} calls ok, <span className="font-semibold">{cell.calls_failed} failed</span>
          </>
        ) : (
          "calls not tracked for these runs"
        )}
      </p>
      {cell.last_error && (
        <p className="mt-2 rounded border border-hairline px-2 py-1 font-mono text-xs break-all" style={{ color: "var(--div-neg)" }}>
          {cell.last_error}
        </p>
      )}
      <div className="mt-3">
        <HostTable hosts={cell.hosts} />
      </div>
      {runs && runs.length > 0 && (
        <div className="mt-3">
          <h3 className="text-xs font-semibold text-ink-2">Runs</h3>
          <ul className="mt-1 flex flex-col gap-1 text-xs">
            {runs.map((r) => {
              const secs =
                r.finished_at != null
                  ? Math.round((new Date(r.finished_at).getTime() - new Date(r.started_at).getTime()) / 1000)
                  : null;
              return (
                <li key={r.id} className="tnum text-ink-2">
                  #{r.id} · {new Date(r.started_at).toLocaleTimeString()} ·{" "}
                  <span style={{ color: r.status === "error" ? "var(--div-neg)" : undefined }}>{r.status}</span> ·{" "}
                  {r.rows_upserted} rows · {secs != null ? `${secs}s` : "—"}
                  {r.calls_ok != null && ` · ${r.calls_ok} ok / ${r.calls_failed ?? 0} failed calls`}
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </section>
  );
}

export default function IngestionLogPage() {
  const [days, setDays] = useState(14);
  const [selected, setSelected] = useState<{ date: string; source: string } | null>(null);
  const { data, isLoading } = useQuery({
    queryKey: ["ingest-daily", days],
    queryFn: () => api.ingestDaily(days),
    refetchInterval: 60_000,
  });
  if (isLoading || !data) return <p className="text-sm text-muted">Loading the ingestion log…</p>;

  const cellMap = new Map(data.cells.map((c) => [`${c.date}|${c.source}`, c]));
  const selectedCell = selected ? cellMap.get(`${selected.date}|${selected.source}`) : undefined;
  const t = data.totals;
  const callsTotal = t.calls_ok + t.calls_failed;

  return (
    <div className="flex flex-col gap-4">
      <div className="max-w-3xl">
        <h1 className="text-2xl font-semibold">Ingestion log</h1>
        <p className="mt-1 text-sm text-ink-2">
          Every data refresh, day by day: which sources worked and which failed, and every outbound call behind them
          (SEC, Senate, Yahoo, FRED, USAspending…) with its HTTP status. A source can finish <b>OK</b> while some of
          its calls failed — those days show as <b>Partial</b>, so a few silently missing tickers never hide. Days are
          UTC. Tap a cell for hosts, status codes and sample errors.
        </p>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm text-ink-2">Window:</span>
        {RANGES.map((r) => (
          <button
            key={r}
            onClick={() => setDays(r)}
            className={`rounded-md border px-2 py-0.5 text-sm ${
              r === days ? "border-ink font-semibold text-ink" : "border-hairline text-ink-2 hover:text-ink"
            }`}
          >
            {r} days
          </button>
        ))}
      </div>

      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <Tile
          label="Call success rate"
          value={t.call_success_rate != null ? `${(t.call_success_rate * 100).toFixed(1)}%` : "—"}
          sub={`${callsTotal.toLocaleString()} calls tracked`}
        />
        <Tile label="Calls OK" value={t.calls_ok.toLocaleString()} />
        <Tile
          label="Calls failed"
          value={t.calls_failed.toLocaleString()}
          color={t.calls_failed ? "var(--div-neg)" : undefined}
        />
        <Tile
          label="Source runs failed"
          value={`${t.error_runs} / ${t.runs}`}
          color={t.error_runs ? "var(--div-neg)" : undefined}
          sub="a failed run wrote nothing"
        />
      </div>

      <section className="rounded-lg border border-hairline bg-surface p-4">
        <h2 className="text-sm font-semibold text-ink-2">Day by day</h2>
        <p className="mt-0.5 text-xs text-muted">
          {Object.entries(STATUS)
            .filter(([k]) => k !== "running")
            .map(([k, s]) => (
              <span key={k} className="mr-3 whitespace-nowrap">
                <span style={{ color: s.color }}>{s.icon}</span> {s.label}
              </span>
            ))}
          · numbers = failed / total calls
        </p>
        {data.sources.length === 0 ? (
          <p className="mt-3 text-sm text-muted">No ingestion runs in this window yet.</p>
        ) : (
          <div className="mt-3 overflow-x-auto">
            <table className="text-sm">
              <thead>
                <tr className="text-left text-xs text-muted">
                  <th className="sticky left-0 bg-surface py-1 pr-3 font-medium">Day</th>
                  <th className="py-1 pr-3 text-right font-medium">Calls</th>
                  {data.sources.map((s) => (
                    <th key={s} className="px-1 py-1 text-center font-medium">
                      {s}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.days.map((d) => (
                  <tr key={d.date} className="border-t border-hairline">
                    <td className="tnum sticky left-0 bg-surface py-1 pr-3 whitespace-nowrap">
                      {new Date(`${d.date}T00:00:00Z`).toLocaleDateString(undefined, {
                        weekday: "short",
                        month: "short",
                        day: "numeric",
                        timeZone: "UTC",
                      })}
                    </td>
                    <td className="tnum py-1 pr-3 text-right whitespace-nowrap text-xs">
                      {d.runs === 0 ? (
                        <span className="text-muted">no refresh</span>
                      ) : (
                        <>
                          <span style={{ color: d.calls_failed ? "var(--div-neg)" : undefined }}>{d.calls_failed}</span>
                          <span className="text-muted"> / {d.calls_ok + d.calls_failed}</span>
                        </>
                      )}
                    </td>
                    {data.sources.map((s) => {
                      const c = cellMap.get(`${d.date}|${s}`);
                      const st = STATUS[c?.status ?? "none"];
                      const isSel = selected?.date === d.date && selected?.source === s;
                      return (
                        <td key={s} className="px-1 py-1 text-center">
                          {c ? (
                            <button
                              onClick={() => setSelected(isSel ? null : { date: d.date, source: s })}
                              title={`${s} · ${d.date}: ${st.label} — ${st.hint}`}
                              className={`tnum min-w-14 rounded border px-1.5 py-0.5 text-xs whitespace-nowrap ${
                                isSel ? "border-ink" : "border-hairline hover:border-ink-2"
                              }`}
                              style={{ color: st.color }}
                            >
                              {st.icon}{" "}
                              {c.tracked ? `${c.calls_failed}/${c.calls_ok + c.calls_failed}` : st.label}
                            </button>
                          ) : (
                            <span className="text-xs text-muted">·</span>
                          )}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {selectedCell && <CellDetail cell={selectedCell} onClose={() => setSelected(null)} />}

      <section className="rounded-lg border border-hairline bg-surface p-4">
        <h2 className="text-sm font-semibold text-ink-2">By host, last {days} days</h2>
        <p className="mt-0.5 text-xs text-muted">
          Which providers answer. 403 = the site refuses us (blocked or moved), 429 = rate-limited, "no data" = Yahoo
          returned an empty answer (often throttling), "error" = timeout or connection failure.
        </p>
        <div className="mt-3">
          <HostTable hosts={data.hosts} />
        </div>
      </section>
    </div>
  );
}
