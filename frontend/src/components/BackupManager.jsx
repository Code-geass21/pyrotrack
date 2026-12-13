import React, { useState, useEffect, useCallback } from "react";
import { motion, AnimatePresence } from "framer-motion";
import toast from "react-hot-toast";
import {
  HardDrive,
  Server,
  Upload,
  Download,
  RotateCcw,
  Paperclip,
  Clock,
  RefreshCw,
  AlertTriangle,
  X,
} from "lucide-react";

function formatBytes(bytes) {
  if (!bytes) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export default function BackupManager({
  isOpen,
  onClose,
  token,
  onUnauthorized,
  onRestoreStart,
}) {
  const [activeTab, setActiveTab] = useState("app");
  const [data, setData] = useState({
    app_backups: [],
    host_backups: [],
    host_mounted: false,
    auto_schedule: null,
  });
  const [isLoading, setIsLoading] = useState(false);
  const [busyAction, setBusyAction] = useState(null);

  const fetchBackups = useCallback(async () => {
    if (!token) return;
    setIsLoading(true);
    try {
      const res = await fetch("/api/v1/backups", {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (res.status === 401) {
        onUnauthorized();
        return;
      }
      if (!res.ok) throw new Error(`Failed to load backups (${res.status})`);
      const json = await res.json();
      setData(json);
    } catch (err) {
      toast.error(err.message);
    } finally {
      setIsLoading(false);
    }
  }, [token, onUnauthorized]);

  useEffect(() => {
    if (isOpen) fetchBackups();
  }, [isOpen, fetchBackups]);

  useEffect(() => {
    if (!isOpen) return;
    const onKeyDown = (e) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [isOpen, onClose]);

  const handleCreateBackup = async (target) => {
    setBusyAction(`create-${target}`);
    try {
      const res = await fetch(`/api/v1/backups/create?target=${target}`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
      });
      if (res.status === 401) {
        onUnauthorized();
        return;
      }
      const resData = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(resData.detail || `Backup failed (${res.status})`);
      const label = target === "host" ? "Host folder" : "App vault";
      toast.success(`${label} backup saved (${resData.receipts_count} attachments)`);
      setActiveTab(target);
      await fetchBackups();
    } catch (err) {
      toast.error(err.message);
    } finally {
      setBusyAction(null);
    }
  };

  const handleDownloadSaved = async (target, filename) => {
    setBusyAction(`dl-${filename}`);
    try {
      const params = new URLSearchParams({ target, filename });
      const res = await fetch(`/api/v1/backups/download?${params.toString()}`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (res.status === 401) {
        onUnauthorized();
        return;
      }
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.detail || `Download failed (${res.status})`);
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      toast.success(`Downloaded ${filename}`);
    } catch (err) {
      toast.error(err.message);
    } finally {
      setBusyAction(null);
    }
  };

  const handleRestoreSaved = async (target, item) => {
    const confirmed = window.confirm(
      `Restore "${item.filename}" (${item.receipts_count} attachments)?\n\nThis will overwrite the current database and receipts, then reboot the backend.`
    );
    if (!confirmed) return;

    setBusyAction(`restore-${item.filename}`);
    try {
      const res = await fetch("/api/v1/backups/restore", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ target, filename: item.filename }),
      });
      if (res.status === 401) {
        onUnauthorized();
        return;
      }
      const resData = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(resData.detail || `Restore failed (${res.status})`);
      onClose();
      onRestoreStart(resData.receipts_restored);
    } catch (err) {
      toast.error(err.message);
    } finally {
      setBusyAction(null);
    }
  };

  const handleUploadRestore = async (event) => {
    const file = event.target.files[0];
    event.target.value = "";
    if (!file) return;
    if (!window.confirm(`Restore uploaded file "${file.name}"? This will overwrite your current database and receipts.`)) {
      return;
    }

    setBusyAction("upload-restore");
    const formData = new FormData();
    formData.append("file", file);
    try {
      const res = await fetch("/api/v1/restore", {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: formData,
      });
      if (res.status === 401) {
        onUnauthorized();
        return;
      }
      const resData = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(resData.detail || `Restore failed (${res.status})`);
      onClose();
      onRestoreStart(resData.receipts_restored);
    } catch (err) {
      toast.error(err.message);
    } finally {
      setBusyAction(null);
    }
  };

  const currentList = activeTab === "app" ? data.app_backups : data.host_backups;

  return (
    <AnimatePresence>
      {isOpen && (
        <>
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            onClick={onClose}
            className="fixed inset-0 bg-black/75 backdrop-blur-sm z-40"
          />

          <motion.div
            initial={{ opacity: 0, scale: 0.95, y: "-50%", x: "-50%" }}
            animate={{ opacity: 1, scale: 1, y: "-50%", x: "-50%" }}
            exit={{ opacity: 0, scale: 0.95, y: "-50%", x: "-50%" }}
            className="fixed top-1/2 left-1/2 w-[95vw] max-w-2xl bg-slate-900 border border-slate-700 shadow-2xl z-50 rounded-xl overflow-hidden flex flex-col max-h-[88vh]"
          >
            {/* Header */}
            <div className="p-5 border-b border-slate-800 flex justify-between items-center bg-slate-950">
              <div>
                <h2 className="text-lg font-black text-[#00D4FF] tracking-wider flex items-center gap-2">
                  <HardDrive className="w-5 h-5" />
                  BACKUP &amp; RECOVERY VAULT
                </h2>
                <p className="text-xs text-slate-400 mt-0.5 flex items-center gap-1.5">
                  <Clock className="w-3 h-3 text-emerald-400" />
                  {data.auto_schedule
                    ? `Daily host auto-backup scheduled at ${data.auto_schedule} IST`
                    : "Daily auto-backup disabled"}
                </p>
              </div>
              <button
                onClick={onClose}
                className="text-slate-400 hover:text-white p-1 rounded hover:bg-slate-800 transition-colors"
                aria-label="Close"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            {/* Action Bar */}
            <div className="p-4 bg-[#080C10]/80 border-b border-slate-800 flex flex-wrap gap-2.5 items-center justify-between">
              <div className="flex flex-wrap gap-2">
                <button
                  onClick={() => handleCreateBackup("app")}
                  disabled={busyAction !== null}
                  className="text-xs font-bold bg-emerald-500/15 text-emerald-400 px-3.5 py-2 rounded-lg border border-emerald-500/30 hover:bg-emerald-500/25 disabled:opacity-50 transition-colors flex items-center gap-1.5"
                >
                  <HardDrive className="w-3.5 h-3.5" />
                  {busyAction === "create-app" ? "Backing up..." : "Backup to App Vault"}
                </button>

                <button
                  onClick={() => handleCreateBackup("host")}
                  disabled={busyAction !== null || !data.host_mounted}
                  title={
                    data.host_mounted
                      ? "Save snapshot to mounted host backup folder"
                      : "Mount /host_backups in docker-compose.yml to enable"
                  }
                  className="text-xs font-bold bg-cyan-500/15 text-[#00D4FF] px-3.5 py-2 rounded-lg border border-cyan-500/30 hover:bg-cyan-500/25 disabled:opacity-40 disabled:cursor-not-allowed transition-colors flex items-center gap-1.5"
                >
                  <Server className="w-3.5 h-3.5" />
                  {busyAction === "create-host" ? "Backing up..." : "Run Host Backup Now"}
                </button>
              </div>

              <div className="flex items-center gap-2">
                <label className="text-xs font-bold bg-amber-500/10 text-amber-400 px-3 py-2 rounded-lg border border-amber-500/25 hover:bg-amber-500/20 transition-colors flex items-center gap-1.5 cursor-pointer">
                  <Upload className="w-3.5 h-3.5" />
                  Upload .zip
                  <input
                    type="file"
                    accept=".zip"
                    className="hidden"
                    disabled={busyAction !== null}
                    onChange={handleUploadRestore}
                  />
                </label>
                <button
                  onClick={fetchBackups}
                  disabled={isLoading}
                  title="Refresh list"
                  className="p-2 rounded-lg bg-slate-800 text-slate-300 border border-slate-700 hover:text-white transition-colors"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${isLoading ? "animate-spin" : ""}`} />
                </button>
              </div>
            </div>

            {/* Tabs */}
            <div className="flex border-b border-slate-800 bg-slate-950/60 px-4 pt-2 gap-2">
              <button
                onClick={() => setActiveTab("app")}
                className={`px-4 py-2 text-xs font-bold uppercase tracking-wider border-b-2 transition-colors flex items-center gap-2 ${
                  activeTab === "app"
                    ? "border-[#00D4FF] text-[#00D4FF]"
                    : "border-transparent text-slate-400 hover:text-slate-200"
                }`}
              >
                <HardDrive className="w-3.5 h-3.5" />
                App Vault ({data.app_backups.length})
              </button>
              <button
                onClick={() => setActiveTab("host")}
                className={`px-4 py-2 text-xs font-bold uppercase tracking-wider border-b-2 transition-colors flex items-center gap-2 ${
                  activeTab === "host"
                    ? "border-[#00D4FF] text-[#00D4FF]"
                    : "border-transparent text-slate-400 hover:text-slate-200"
                }`}
              >
                <Server className="w-3.5 h-3.5" />
                Host Daily Folder ({data.host_backups.length})
              </button>
            </div>

            {/* Backup List */}
            <div className="p-4 overflow-y-auto flex-1 space-y-2.5">
              {activeTab === "host" && !data.host_mounted && (
                <div className="bg-amber-500/10 border border-amber-500/25 text-amber-300 p-3.5 rounded-lg text-xs flex items-start gap-2.5">
                  <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
                  <div>
                    <strong>Host backup folder is not mounted.</strong> Add{" "}
                    <code className="bg-black/40 px-1.5 py-0.5 rounded">
                      /home/tony/pyrotrack_backups:/host_backups
                    </code>{" "}
                    under <code className="bg-black/40 px-1 py-0.5 rounded">volumes:</code> in{" "}
                    <code className="bg-black/40 px-1 py-0.5 rounded">docker-compose.yml</code> to enable automatic daily host backups.
                  </div>
                </div>
              )}

              {isLoading && currentList.length === 0 ? (
                <p className="text-center text-slate-500 text-sm py-10">Loading backups...</p>
              ) : currentList.length === 0 ? (
                <p className="text-center text-slate-500 text-sm italic py-10">
                  No backups saved in this location yet.
                </p>
              ) : (
                currentList.map((item) => (
                  <div
                    key={item.filename}
                    className="bg-slate-950 border border-slate-800 hover:border-slate-700 rounded-lg p-3.5 flex flex-col sm:flex-row sm:items-center justify-between gap-3 transition-colors"
                  >
                    <div className="min-w-0">
                      <div className="text-xs font-bold text-slate-100 truncate">
                        {item.filename}
                      </div>
                      <div className="flex flex-wrap items-center gap-3 mt-1 text-[11px] text-slate-400">
                        <span>{new Date(item.created_at).toLocaleString()}</span>
                        <span>• {formatBytes(item.size_bytes)}</span>
                        <span className="inline-flex items-center gap-1 text-[#00D4FF] font-semibold">
                          <Paperclip className="w-3 h-3" />
                          {item.receipts_count} attachments
                        </span>
                      </div>
                    </div>

                    <div className="flex items-center gap-2 shrink-0">
                      <button
                        onClick={() => handleDownloadSaved(activeTab, item.filename)}
                        disabled={busyAction !== null}
                        title="Download .zip to this computer"
                        className="text-xs bg-slate-800 text-slate-300 px-2.5 py-1.5 rounded border border-slate-700 hover:text-white hover:border-slate-500 disabled:opacity-50 transition-colors flex items-center gap-1.5"
                      >
                        <Download className="w-3.5 h-3.5" />
                        Save Copy
                      </button>
                      <button
                        onClick={() => handleRestoreSaved(activeTab, item)}
                        disabled={busyAction !== null}
                        className="text-xs font-bold bg-amber-500/15 text-amber-400 px-3 py-1.5 rounded border border-amber-500/30 hover:bg-amber-500/25 disabled:opacity-50 transition-colors flex items-center gap-1.5"
                      >
                        <RotateCcw className="w-3.5 h-3.5" />
                        Restore
                      </button>
                    </div>
                  </div>
                ))
              )}
            </div>
          </motion.div>
        </>
      )}
    </AnimatePresence>
  );
}
