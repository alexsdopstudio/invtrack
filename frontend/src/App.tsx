import { useQuery } from "@tanstack/react-query";
import { Link, NavLink, Route, Routes } from "react-router-dom";
import { api } from "./api/client";
import DisclaimerBanner from "./components/DisclaimerBanner";
import Dashboard from "./pages/Dashboard";
import ScreenerPage from "./pages/Screener";
import TickerDetailPage from "./pages/TickerDetail";
import DataHealthPage from "./pages/DataHealth";
import FundsPage from "./pages/Funds";
import IngestionLogPage from "./pages/IngestionLog";
import SwingPage from "./pages/Swing";
import TrackRecordPage from "./pages/TrackRecord";

const navClass = ({ isActive }: { isActive: boolean }) =>
  `rounded-md px-2 py-1 text-sm ${isActive ? "font-semibold text-ink" : "text-ink-2 hover:text-ink"}`;

function UnseenBadge() {
  const { data: alerts } = useQuery({
    queryKey: ["alerts"],
    queryFn: () => api.alerts(),
    refetchInterval: 60_000,
  });
  const unseen = alerts?.filter((a) => !a.seen).length ?? 0;
  if (unseen === 0) return null;
  return (
    <span
      className="rounded-full px-1.5 text-xs font-semibold tnum"
      style={{ background: "var(--div-neg)", color: "#fff" }}
      title={`${unseen} unread alerts — see Activity on the dashboard`}
    >
      {unseen}
    </span>
  );
}

export default function App() {
  return (
    <div className="min-h-screen">
      <header className="border-b border-hairline bg-surface">
        <div className="mx-auto flex max-w-6xl flex-wrap items-baseline gap-3 px-4 py-3">
          <Link to="/" className="text-lg font-semibold tracking-tight">
            InvTrack
          </Link>
          <nav className="flex flex-wrap items-baseline gap-1">
            <NavLink to="/" end className={navClass}>
              Dashboard
            </NavLink>
            <UnseenBadge />
            <NavLink to="/swing" className={navClass}>
              Swing
            </NavLink>
            <NavLink to="/screener" className={navClass}>
              Screener
            </NavLink>
            <NavLink to="/funds" className={navClass}>
              Funds
            </NavLink>
            <NavLink to="/track-record" className={navClass}>
              Track record
            </NavLink>
            <NavLink to="/data-health" className={navClass}>
              Data health
            </NavLink>
            <NavLink to="/ingestion" className={navClass}>
              Ingestion log
            </NavLink>
          </nav>
          <span className="ml-auto hidden text-sm text-ink-2 sm:inline">
            congressional + insider + fundamentals research
          </span>
        </div>
      </header>
      <DisclaimerBanner />
      <main className="mx-auto max-w-6xl px-4 py-6">
        <Routes>
          <Route path="/" element={<Dashboard />} />
          <Route path="/swing" element={<SwingPage />} />
          <Route path="/screener" element={<ScreenerPage />} />
          <Route path="/funds" element={<FundsPage />} />
          <Route path="/data-health" element={<DataHealthPage />} />
          <Route path="/ingestion" element={<IngestionLogPage />} />
          <Route path="/track-record" element={<TrackRecordPage />} />
          <Route path="/ticker/:ticker" element={<TickerDetailPage />} />
        </Routes>
      </main>
    </div>
  );
}
