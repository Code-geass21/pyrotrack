# 🔥 PYROTRACK

> A privacy-first, zero-trace platform for cooking gas utilization monitoring, delivery tracking, and automated vault backups—built with data sovereignty in mind.

![React](https://img.shields.io/badge/React-20232A?style=for-the-badge&logo=react&logoColor=61DAFB)
![Vite](https://img.shields.io/badge/Vite-B73BFE?style=for-the-badge&logo=vite&logoColor=FFD62E)
![Tailwind CSS](https://img.shields.io/badge/Tailwind_CSS-38B2AC?style=for-the-badge&logo=tailwind-css&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-109989?style=for-the-badge&logo=fastapi&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-07405E?style=for-the-badge&logo=sqlite&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2CA5E0?style=for-the-badge&logo=docker&logoColor=white)

Pyrotrack is a self-hosted household logistics platform that transforms LPG cylinder management into a data-driven dashboard. Designed for privacy and single-container Docker deployment, Pyrotrack keeps all records, receipts, and scheduled backups entirely inside your own infrastructure.

---

## 📸 Screenshots

### 📊 Live Dashboard & Tank Visualizer
> *The fluid-animated LPG cylinder, inbound delivery tracker, live Indian Standard Time (IST) clock, and cylinder log.*
![Pyrotrack Dashboard](docs/dashboard.png) <!-- ⚠️ Place your dashboard.png image inside the 'docs' folder -->

### 📈 Intelligence, Analytics & Vault Controls
> *Lifespan trends, agency vs. tip cost breakdown, price inflation tracking, and the Backup & Recovery Vault.*
![Pyrotrack Data Page](docs/data-page.png) <!-- ⚠️ Place your data-page.png image inside the 'docs' folder -->

---

## ✨ Key Features

*   **📊 Smart Logistics & Validated Lifecycle Tracking:** Track every cylinder from `Ordered` ➔ `In Transit` ➔ `In Reserve (Received)` ➔ `Active (Connected)` ➔ `Finished (Empty)` with one-click stage actions, inline editing, and backend chronological date validation.
*   **🚚 Inbound Delivery Tracker:** Automatically displays an animated delivery banner whenever a cylinder has been ordered and is awaiting arrival.
*   **⏱️ Fluid-Animated LPG Tank & Live IST Clock:** Visualizes remaining gas percentage against your historical average burn rate (shifting to a low-fuel alert below 25%), paired with a live cylinder-styled Indian Standard Time (IST) clock.
*   **📈 Deep Financial Analytics & Automated Insights:**
    *   **KPI Summary Cards:** Average utilization (days), average cost per day (₹), total spend, and average delivery lead time.
    *   **Interactive Charts:** Cylinder lifespan bar chart (last 12 finished cylinders), Agency Cost vs. Tip/Commission donut chart, and a Price Inflation line chart (last 24 orders).
    *   **Automated Insights:** Highlights peak-efficiency and highest-cost cylinders, slowest delivery lead time, and active cylinder duration.
*   **🧾 Authenticated Receipt Vault:** Upload and view JPG, PNG, WEBP, or PDF receipts (up to 10 MB) per delivery through authenticated, path-validated API endpoints with automatic cleanup of replaced or deleted files.
*   **🔐 Hardened Multi-User Authentication:** JWT authentication (30-day expiry) with bcrypt password hashing, mandatory signing key validation, server-side session revocation (`token_version`) on logout or credential updates, and strict per-user data isolation.
*   **📋 Centralized Connection Profile:** Store one-time agency metadata (Brand, Agency, Consumer/Cylinder #, Registered Name, Location, Contact Numbers, Delivery Boy details, and Notes) independently from individual orders.
*   **🛡️ Immutable Audit Logging:** Built-in slide-over security viewer recording every `CREATE`, `UPDATE`, `DELETE`, and `UPDATE_PROFILE` event with exact local timestamps and field-level diffs.
*   **💾 Dual-Tier Backup & Self-Healing Recovery Vault:** Supports atomic online SQLite snapshots to both an internal **App Vault** and a mounted **Host Daily Folder** with scheduled automatic daily backups, retention pruning, one-click restore, and self-healing schema migrations on boot.

---

## 🛠️ Technology Stack

| Layer | Technologies Used |
| :--- | :--- |
| **Frontend** | React 18, Vite 5, Tailwind CSS 3, Framer Motion, Recharts, Lucide React, React Hot Toast |
| **Backend** | Python 3.11, FastAPI (`v2.0.2`), Uvicorn, SQLAlchemy (Async), Pydantic, PyJWT, Bcrypt |
| **Database** | SQLite (`aiosqlite`) with Write-Ahead Logging (WAL), foreign keys, and busy-timeout enabled |
| **Deployment** | Docker, Docker Compose (Multi-stage Node 18 + Python 3.11 build serving static assets via FastAPI) |

---

## 🚀 Getting Started

Pyrotrack is built for single-container deployment via Docker Compose (ideal for home servers, Raspberry Pi, or Portainer).

### 1. Generate a Secret Key
Pyrotrack **requires** `PYROTRACK_SECRET_KEY` to be set (minimum 32 characters) and will refuse to start without it. Generate a secure key and save it in a `.env` file next to your `docker-compose.yml`:

```bash
echo "PYROTRACK_SECRET_KEY=$(openssl rand -hex 32)" > .env
```

### 2. Configure `docker-compose.yml`
Set your local timezone (`TZ`) and optionally mount a host directory to `/host_backups` to enable automatic daily off-volume backups:

```yaml
version: '3.8'

services:
  pyrotrack:
    build:
      context: .
      dockerfile: Dockerfile
    container_name: pyrotrack_app
    ports:
      - "8088:8000"
    environment:
      - TZ=Asia/Kolkata
      - PYROTRACK_SECRET_KEY=${PYROTRACK_SECRET_KEY}
      - AUTO_BACKUP_ENABLED=true
      - AUTO_BACKUP_TIME=02:00
      - AUTO_BACKUP_KEEP_DAYS=30
      - APP_BACKUP_KEEP_COUNT=15
    volumes:
      - pyrotrack_db:/app/data
      - ./backups:/host_backups
    restart: unless-stopped

volumes:
  pyrotrack_db:
```

### 3. Deploy
Clone the repository, create your `.env` file, and build the container:

```bash
git clone [https://github.com/Code-geass21/pyrotrack.git](https://github.com/Code-geass21/pyrotrack.git)
cd pyrotrack
echo "PYROTRACK_SECRET_KEY=$(openssl rand -hex 32)" > .env
docker compose up -d --build
```

Access the application at `http://localhost:8088` and click **Register** to create your household account.

---

## ⚙️ Environment Variables

| Variable | Required | Default | Description |
| :--- | :---: | :--- | :--- |
| `PYROTRACK_SECRET_KEY` | **Yes** | — | JWT signing secret. Must be at least 32 characters long. |
| `TZ` | No | `UTC` | Container timezone (e.g., `Asia/Kolkata`) used for audit timestamps and backup scheduling. |
| `AUTO_BACKUP_ENABLED` | No | `true` | Enables or disables the daily background host backup scheduler. |
| `AUTO_BACKUP_TIME` | No | `02:00` | Daily backup time in `HH:MM` (24-hour format, local container timezone). |
| `AUTO_BACKUP_KEEP_DAYS` | No | `30` | Retention window (in days) for automatic backups stored in `HOST_BACKUP_DIR`. |
| `APP_BACKUP_KEEP_COUNT` | No | `15` | Maximum number of manual snapshots retained inside the internal App Vault. |
| `HOST_BACKUP_DIR` | No | `/host_backups` | Container path where the host backup volume is mounted. |
| `SEED_DEFAULT_USER` | No | `false` | Set to `true` only if you want to seed a default account (`family` / `password`) on an empty database. |

---

## 📦 Backup & Recovery Mechanics

Open the **Backups** modal from the dashboard header to manage both storage tiers:

1.  **App Vault (On-Demand Snapshots):** Click **Backup to App Vault** to create an atomic online SQLite snapshot (using SQLite's native `.backup()` API—safely capturing WAL transactions) bundled with all uploaded receipts into `/app/data/backups`. Older snapshots are automatically pruned based on `APP_BACKUP_KEEP_COUNT`.
2.  **Host Daily Folder (Automated & On-Demand):** When `/host_backups` is mounted, Pyrotrack automatically saves a daily `.zip` archive at `AUTO_BACKUP_TIME` and prunes archives older than `AUTO_BACKUP_KEEP_DAYS`. You can also trigger one immediately with **Run Host Backup Now**.
3.  **Download or Restore:**
    *   Click **Save Copy** on any saved archive to download the `.zip` locally.
    *   Click **Restore** on any saved archive—or **Upload `.zip`** (up to 100 MB) to restore an external backup.
    *   During restore, Pyrotrack validates the archive, rotates the active database and receipts folder to `.bak` backups, swaps in the restored snapshot, and exits cleanly so Docker's `unless-stopped` policy immediately restarts the container and applies any missing schema columns automatically.

*(Note: Restoring a backup overwrites current active records and receipts. Log in afterward using the credentials that were active when that snapshot was created.)*

---

## 💻 Local Development

To run the frontend dev server with hot-reload against a running backend on port `8088` (configured in `frontend/vite.config.js`):

```bash
cd frontend
npm install
npm run dev
```

---

## 📄 License

This project is licensed under the **GNU Affero General Public License v3.0 (AGPL-3.0)**.
