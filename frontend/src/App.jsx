import React, { useState, useEffect } from "react";
import toast, { Toaster } from "react-hot-toast";
import {
  HardDrive,
  ClipboardList,
  ShieldCheck,
  Settings,
  LogOut,
} from "lucide-react";
import DataGrid from "./components/DataGrid";
import LiquidTank from "./components/LiquidTank";
import DeliveryTracker from "./components/DeliveryTracker";
import AuditLogViewer from "./components/AuditLogViewer";
import Insights from "./components/Insights";
import Auth from "./components/Auth";
import AccountSettings from "./components/AccountSettings";
import GasConnectionInfo from "./components/GasConnectionInfo";
import HorizontalClock from "./components/HorizontalClock";
import BackupManager from "./components/BackupManager";

export default function App() {
  const [token, setTokenState] = useState(localStorage.getItem("pyro_token"));
  const [entries, setEntries] = useState([]);
  const [error, setError] = useState(null);
  const [isAuditOpen, setIsAuditOpen] = useState(false);
  const [isSettingsOpen, setIsSettingsOpen] = useState(false);
  const [isGasInfoOpen, setIsGasInfoOpen] = useState(false);
  const [isBackupOpen, setIsBackupOpen] = useState(false);
  const [isRebooting, setIsRebooting] = useState(false);

  const setToken = (newToken) => {
    if (newToken) localStorage.setItem("pyro_token", newToken);
    else localStorage.removeItem("pyro_token");
    setTokenState(newToken);
  };

  const fetchEntries = async () => {
    if (!token) return;
    try {
      const res = await fetch("/api/v1/entries", { headers: { "Authorization": `Bearer ${token}` } });
      if (res.status === 401) { setToken(null); return; }
      if (!res.ok) throw new Error(`API returned status: ${res.status}`);
      const data = await res.json();
      setEntries(data);
      setError(null);
    } catch (err) { setError(err.message); }
  };

  useEffect(() => { fetchEntries(); }, [token]);

  const handleLogout = async () => {
    try {
      await fetch("/api/v1/logout", {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
      });
    } catch {
      // Still clear local session if network fails
    } finally {
      setToken(null);
      toast.success("Logged out");
    }
  };

  const handleRestoreStart = (receiptsCount) => {
    setIsRebooting(true);
    if (typeof receiptsCount === "number") {
      toast.success(`Restoring database + ${receiptsCount} attachments...`);
    }
    setTimeout(() => {
      window.location.reload();
    }, 5000);
  };

  const toaster = (
    <Toaster
      position="bottom-right"
      toastOptions={{
        style: {
          background: "#0f172a",
          color: "#f8fafc",
          border: "1px solid #334155",
          fontSize: "13px",
        },
      }}
    />
  );

  if (!token) return <>{toaster}<Auth setToken={setToken} /></>;

  return (
    <div className="min-h-screen bg-[#080C10] p-8 text-white font-sans selection:bg-[#00D4FF] selection:text-black relative">
      {toaster}
      {isRebooting && (
        <div className="fixed inset-0 bg-black/90 z-50 flex flex-col items-center justify-center backdrop-blur-sm">
          <div className="w-16 h-16 border-4 border-[#00D4FF] border-t-transparent rounded-full animate-spin mb-4"></div>
          <h2 className="text-2xl font-black text-[#00D4FF] tracking-widest">RESTORING VAULT</h2>
          <p className="text-slate-400 mt-2">Rebooting backend server. Please wait...</p>
        </div>
      )}

      <div className="max-w-7xl mx-auto">
        <header className="mb-10 flex flex-col md:flex-row justify-between items-start md:items-end gap-4">
          <div>
            <h1 className="text-3xl font-black text-[#00D4FF] tracking-widest drop-shadow-[0_0_10px_rgba(0,212,255,0.3)]">PYROTRACK</h1>
            <p className="text-slate-500 text-sm mt-1">Cooking Gas Intelligence & Logistics</p>
          </div>

          <div className="flex flex-col items-end gap-4">
            {/* LIVE HORIZONTAL CLOCK */}
            <HorizontalClock />

            <div className="flex flex-wrap justify-end gap-3">
              <button
                onClick={() => setIsBackupOpen(true)}
                className="text-xs font-bold bg-emerald-500/10 text-emerald-400 px-4 py-2 rounded border border-emerald-500/20 hover:bg-emerald-500/20 transition-colors flex items-center gap-2"
              >
                <HardDrive className="w-3.5 h-3.5" /> Backups
              </button>
              <button onClick={() => setIsGasInfoOpen(true)} className="text-xs bg-cyan-500/10 text-cyan-400 px-4 py-2 rounded border border-cyan-500/20 hover:bg-cyan-500/20 transition-colors flex items-center gap-2">
                <ClipboardList className="w-3.5 h-3.5" /> Connection Info
              </button>
              <button onClick={() => setIsAuditOpen(true)} className="text-xs bg-slate-800 text-slate-300 px-4 py-2 rounded border border-slate-700 hover:border-slate-500 hover:text-white transition-colors flex items-center gap-2">
                <ShieldCheck className="w-3.5 h-3.5" /> Audit Logs
              </button>
              <button onClick={() => setIsSettingsOpen(true)} className="text-xs bg-indigo-500/10 text-indigo-400 px-4 py-2 rounded border border-indigo-500/20 hover:bg-indigo-500/20 transition-colors flex items-center gap-2">
                <Settings className="w-3.5 h-3.5" /> Account
              </button>
              <button onClick={handleLogout} className="text-xs bg-red-500/10 text-red-400 px-4 py-2 rounded border border-red-500/20 hover:bg-red-500/20 transition-colors flex items-center gap-2">
                <LogOut className="w-3.5 h-3.5" /> Log Out
              </button>
            </div>
          </div>
        </header>

        {error && !isRebooting && <div className="bg-red-500/10 border border-red-500/20 text-red-400 p-4 rounded-lg mb-8"><strong>Connection Error:</strong> {error}</div>}

        <DeliveryTracker entries={entries} />

        <div className="grid grid-cols-1 xl:grid-cols-[1fr_2fr] gap-8">
          <div className="space-y-8">
            <LiquidTank entries={entries} />
          </div>
          <div>
            <DataGrid entries={entries} refreshData={fetchEntries} token={token} />
          </div>
        </div>

        <Insights entries={entries} />
      </div>
      <AuditLogViewer isOpen={isAuditOpen} onClose={() => setIsAuditOpen(false)} token={token} />
      <AccountSettings isOpen={isSettingsOpen} onClose={() => setIsSettingsOpen(false)} token={token} setToken={setToken} />
      <GasConnectionInfo isOpen={isGasInfoOpen} onClose={() => setIsGasInfoOpen(false)} token={token} />
      <BackupManager
        isOpen={isBackupOpen}
        onClose={() => setIsBackupOpen(false)}
        token={token}
        onUnauthorized={() => setToken(null)}
        onRestoreStart={handleRestoreStart}
      />
    </div>
  );
}
