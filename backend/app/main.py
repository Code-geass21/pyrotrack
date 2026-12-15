import asyncio
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
import io
import json
import logging
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
from typing import List, Optional
import zipfile

import bcrypt
from fastapi import BackgroundTasks, Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from fastapi.staticfiles import StaticFiles
import jwt
from pydantic import BaseModel, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from .database import Base, async_session, engine, get_db
from .models import AuditLog, Entry, User

logger = logging.getLogger("pyrotrack")
logger.setLevel(logging.INFO)
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(levelname)s:     [pyrotrack] %(message)s"))
    logger.addHandler(_handler)

DATA_DIR = "/app/data"
RECEIPTS_DIR = os.path.join(DATA_DIR, "receipts")
APP_BACKUP_DIR = os.path.join(DATA_DIR, "backups")
HOST_BACKUP_DIR = os.environ.get("HOST_BACKUP_DIR", "/host_backups")
AUTO_BACKUP_ENABLED = os.environ.get("AUTO_BACKUP_ENABLED", "true").lower() == "true"
AUTO_BACKUP_TIME = os.environ.get("AUTO_BACKUP_TIME", "02:00")  # HH:MM in TZ (IST)
AUTO_BACKUP_KEEP_DAYS = int(os.environ.get("AUTO_BACKUP_KEEP_DAYS", "30"))
APP_BACKUP_KEEP_COUNT = int(os.environ.get("APP_BACKUP_KEEP_COUNT", "15"))

os.makedirs(RECEIPTS_DIR, exist_ok=True)
os.makedirs(APP_BACKUP_DIR, exist_ok=True)

SECRET_KEY = os.environ.get("PYROTRACK_SECRET_KEY", "")
if len(SECRET_KEY) < 32:
    raise RuntimeError("PYROTRACK_SECRET_KEY env var must be set and at least 32 characters long.")

ALGORITHM = "HS256"
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/token")

ALLOWED_RECEIPT_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".pdf"}
ALLOWED_RECEIPT_MIMES = {"image/jpeg", "image/png", "image/webp", "application/pdf"}
MAX_RECEIPT_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_RESTORE_BYTES = 100 * 1024 * 1024  # 100 MB
DB_FILENAMES = {"util_data.db", "util_data.db-wal", "util_data.db-shm"}


def _truncate_bcrypt_bytes(password: str) -> bytes:
    return password.encode("utf-8")[:72]


def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        return bcrypt.checkpw(_truncate_bcrypt_bytes(plain_password), hashed_password.encode("utf-8"))
    except Exception:
        return False


def get_password_hash(password: str) -> str:
    return bcrypt.hashpw(_truncate_bcrypt_bytes(password), bcrypt.gensalt()).decode("utf-8")


def resolve_receipt_file(receipt_path: Optional[str]) -> Optional[str]:
    if not receipt_path:
        return None
    filename = os.path.basename(receipt_path)
    full_path = os.path.realpath(os.path.join(RECEIPTS_DIR, filename))
    receipts_root = os.path.realpath(RECEIPTS_DIR)
    if not full_path.startswith(receipts_root + os.sep):
        return None
    return full_path


def _build_backup_zip_sync(target_dir: str, prefix: str) -> dict:
    if not os.path.isdir(target_dir):
        raise RuntimeError(f"Backup directory does not exist: {target_dir}")

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    zip_name = f"pyrotrack_{prefix}_{timestamp}.zip"
    final_zip_path = os.path.join(target_dir, zip_name)
    tmp_zip_path = final_zip_path + ".tmp"
    db_src_path = os.path.join(DATA_DIR, "util_data.db")

    receipts_count = 0
    with tempfile.TemporaryDirectory(prefix="bk_snap_", dir=DATA_DIR) as snap_dir:
        db_snap_path = os.path.join(snap_dir, "util_data.db")

        # Atomic online SQLite backup (safely includes WAL data without copying -wal/-shm)
        src_conn = sqlite3.connect(db_src_path, timeout=15)
        dst_conn = sqlite3.connect(db_snap_path)
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()

        with zipfile.ZipFile(tmp_zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(db_snap_path, "util_data.db")

            if os.path.isdir(RECEIPTS_DIR):
                for root, _, files in os.walk(RECEIPTS_DIR):
                    for fname in sorted(files):
                        if fname.startswith("."):
                            continue
                        full_path = os.path.join(root, fname)
                        arcname = os.path.relpath(full_path, DATA_DIR)  # receipts/<filename>
                        zf.write(full_path, arcname)
                        receipts_count += 1

    os.replace(tmp_zip_path, final_zip_path)
    return {
        "filename": zip_name,
        "path": final_zip_path,
        "size_bytes": os.path.getsize(final_zip_path),
        "receipts_count": receipts_count,
        "created_at": datetime.now().isoformat(),
    }


def _prune_old_backups(target_dir: str, prefix: str, keep_days: int = None, keep_count: int = None):
    if not os.path.isdir(target_dir):
        return
    files = sorted(
        (
            f for f in Path(target_dir).glob(f"pyrotrack_{prefix}_*.zip")
            if f.is_file()
        ),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if keep_count is not None and len(files) > keep_count:
        for old_file in files[keep_count:]:
            try:
                old_file.unlink()
            except OSError:
                pass
    if keep_days is not None:
        cutoff = datetime.now().timestamp() - (keep_days * 86400)
        for f in files:
            if f.stat().st_mtime < cutoff:
                try:
                    f.unlink()
                except OSError:
                    pass


async def create_backup_snapshot(target: str = "app") -> dict:
    if target == "host":
        if not os.path.isdir(HOST_BACKUP_DIR):
            raise HTTPException(
                status_code=400,
                detail=f"Host backup folder ({HOST_BACKUP_DIR}) is not mounted in Docker.",
            )
        info = await asyncio.to_thread(_build_backup_zip_sync, HOST_BACKUP_DIR, "auto")
        await asyncio.to_thread(_prune_old_backups, HOST_BACKUP_DIR, "auto", keep_days=AUTO_BACKUP_KEEP_DAYS)
        return info

    os.makedirs(APP_BACKUP_DIR, exist_ok=True)
    info = await asyncio.to_thread(_build_backup_zip_sync, APP_BACKUP_DIR, "manual")
    await asyncio.to_thread(_prune_old_backups, APP_BACKUP_DIR, "manual", keep_count=APP_BACKUP_KEEP_COUNT)
    return info


def _resolve_backup_file(target: str, filename: str) -> str:
    if target == "app":
        base_dir = APP_BACKUP_DIR
    elif target == "host":
        base_dir = HOST_BACKUP_DIR
    else:
        raise HTTPException(status_code=400, detail="target must be 'app' or 'host'")

    clean_name = os.path.basename(filename or "")
    if not clean_name.lower().endswith(".zip") or clean_name != filename:
        raise HTTPException(status_code=400, detail="Invalid backup filename.")

    full_path = os.path.realpath(os.path.join(base_dir, clean_name))
    base_real = os.path.realpath(base_dir)
    if not full_path.startswith(base_real + os.sep) or not os.path.isfile(full_path):
        raise HTTPException(status_code=404, detail="Backup file not found.")
    return full_path


def _count_zip_attachments(zip_path: str) -> int:
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            count = 0
            for name in zf.namelist():
                norm = name.replace("\\", "/")
                fname = os.path.basename(norm)
                if not fname or fname.startswith("._"):
                    continue
                if norm.startswith("receipts/") or fname.startswith("receipt_"):
                    if os.path.splitext(fname)[1].lower() in ALLOWED_RECEIPT_EXTS:
                        count += 1
            return count
    except Exception:
        return 0


def _extract_backup_zip(zip_path: str, temp_extract_dir: str) -> int:
    valid_db_found = False
    receipts_restored = 0
    total_uncompressed = 0

    with zipfile.ZipFile(zip_path, "r") as zip_ref:
        for info in zip_ref.infolist():
            total_uncompressed += info.file_size
            if total_uncompressed > MAX_RESTORE_BYTES * 2:
                raise HTTPException(status_code=400, detail="Backup archive is too large.")
            norm_name = info.filename.replace("\\", "/")
            filename = os.path.basename(norm_name)
            if not filename or filename.startswith("._"):
                continue
            if filename in DB_FILENAMES:
                if filename == "util_data.db":
                    valid_db_found = True
                with zip_ref.open(info) as src, open(os.path.join(temp_extract_dir, filename), "wb") as dst:
                    shutil.copyfileobj(src, dst)
            elif norm_name.startswith("receipts/") or filename.startswith("receipt_"):
                ext = os.path.splitext(filename)[1].lower()
                if ext in ALLOWED_RECEIPT_EXTS:
                    with zip_ref.open(info) as src, open(os.path.join(temp_extract_dir, filename), "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    receipts_restored += 1

    if not valid_db_found:
        raise HTTPException(status_code=400, detail="Invalid backup file: util_data.db not found.")
    return receipts_restored


def _has_host_backup_for_date(day_str: str) -> bool:
    if not os.path.isdir(HOST_BACKUP_DIR):
        return False
    return any(Path(HOST_BACKUP_DIR).glob(f"pyrotrack_auto_{day_str}_*.zip"))


async def daily_host_backup_loop():
    try:
        hour, minute = [int(x) for x in AUTO_BACKUP_TIME.split(":")]
    except ValueError:
        hour, minute = 2, 0

    logger.info(
        "Daily host auto-backup scheduler started (daily at %02d:%02d with missed-run catch-up)",
        hour,
        minute,
    )

    while True:
        now = datetime.now()
        today_target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        today_str = now.strftime("%Y%m%d")

        if now >= today_target:
            if not os.path.isdir(HOST_BACKUP_DIR):
                logger.warning("Skipping daily host backup: %s is not mounted.", HOST_BACKUP_DIR)
                await asyncio.sleep(300)
                continue

            already_backed_up = await asyncio.to_thread(_has_host_backup_for_date, today_str)
            if not already_backed_up:
                try:
                    info = await create_backup_snapshot("host")
                    logger.info(
                        "Daily host backup saved: %s (%d attachments, %d bytes)",
                        info["filename"],
                        info["receipts_count"],
                        info["size_bytes"],
                    )
                except Exception as e:
                    logger.error("Daily host backup failed: %s", e)
                    await asyncio.sleep(300)
                    continue

        await asyncio.sleep(60)


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

        async def add_column_if_missing(table: str, col: str, col_type: str):
            try:
                await conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col} {col_type}"))
            except Exception as e:
                if "duplicate column" not in str(e).lower():
                    logger.error("Migration failed for %s.%s: %s", table, col, e)

        new_user_columns = [
            ("brand", "VARCHAR"), ("agency", "VARCHAR"), ("cylinder_number", "VARCHAR"),
            ("registered_name", "VARCHAR"), ("agency_location", "VARCHAR"),
            ("agency_number", "VARCHAR"), ("delivery_boy_name", "VARCHAR"),
            ("delivery_boy_number", "VARCHAR"), ("notes", "TEXT"),
        ]
        for col, col_type in new_user_columns:
            await add_column_if_missing("users", col, col_type)

        new_entry_columns = [
            ("user_id", "INTEGER DEFAULT 1"),
            ("commission", "FLOAT DEFAULT 0.0"),
            ("receipt_path", "VARCHAR"),
        ]
        for col, col_type in new_entry_columns:
            await add_column_if_missing("entries", col, col_type)

        await add_column_if_missing("audit_logs", "user_id", "INTEGER DEFAULT 1")
        await add_column_if_missing("users", "token_version", "INTEGER DEFAULT 1")

    if os.environ.get("SEED_DEFAULT_USER", "").lower() == "true":
        async with async_session() as db:
            result = await db.execute(select(User).filter(User.id == 1))
            if not result.scalars().first():
                db.add(User(id=1, username="family", password_hash=get_password_hash("password")))
                await db.commit()

    backup_task = None
    if AUTO_BACKUP_ENABLED:
        backup_task = asyncio.create_task(daily_host_backup_loop())
    try:
        yield
    finally:
        if backup_task:
            backup_task.cancel()
            try:
                await backup_task
            except asyncio.CancelledError:
                pass


app = FastAPI(title="Pyrotrack API", version="2.0.2", lifespan=lifespan)


### ─── AUTH DEPENDENCIES ──────────────────────────
async def get_current_user(token: str = Depends(oauth2_scheme), db: AsyncSession = Depends(get_db)):
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id: str = payload.get("sub")
        token_ver = payload.get("ver")
        if user_id is None or token_ver is None:
            raise HTTPException(status_code=401, detail="Invalid token")
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid token")

    result = await db.execute(select(User).filter(User.id == int(user_id)))
    user = result.scalars().first()
    if user is None or (user.token_version or 1) != token_ver:
        raise HTTPException(status_code=401, detail="Session expired or revoked")
    return user


### ─── PYDANTIC SCHEMAS ─────────────────────────────────────
class UserCreate(BaseModel):
    username: str
    password: str

    @field_validator("password")
    @classmethod
    def validate_password_bytes(cls, v: str) -> str:
        if len(v.encode("utf-8")) > 72:
            raise ValueError("Password cannot exceed 72 UTF-8 bytes")
        return v


class UserResponse(BaseModel):
    username: str
    brand: Optional[str] = None
    agency: Optional[str] = None
    cylinder_number: Optional[str] = None
    registered_name: Optional[str] = None
    agency_location: Optional[str] = None
    agency_number: Optional[str] = None
    delivery_boy_name: Optional[str] = None
    delivery_boy_number: Optional[str] = None
    notes: Optional[str] = None

    class Config:
        from_attributes = True


class UserUpdate(BaseModel):
    username: Optional[str] = None
    password: Optional[str] = None
    current_password: Optional[str] = None
    brand: Optional[str] = None
    agency: Optional[str] = None
    cylinder_number: Optional[str] = None
    registered_name: Optional[str] = None
    agency_location: Optional[str] = None
    agency_number: Optional[str] = None
    delivery_boy_name: Optional[str] = None
    delivery_boy_number: Optional[str] = None
    notes: Optional[str] = None

    @field_validator("password")
    @classmethod
    def validate_password_bytes(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and len(v.encode("utf-8")) > 72:
            raise ValueError("Password cannot exceed 72 UTF-8 bytes")
        return v


class EntryBase(BaseModel):
    ordered: Optional[date] = None
    paid: Optional[float] = None
    commission: Optional[float] = 0.0
    received: Optional[date] = None
    started: Optional[date] = None
    finished: Optional[date] = None


class EntryCreate(EntryBase):
    pass


class EntryUpdate(EntryBase):
    pass


class EntryResponse(EntryBase):
    id: int
    user_id: int
    receipt_path: Optional[str] = None

    class Config:
        from_attributes = True


class AuditLogResponse(BaseModel):
    id: int
    timestamp: datetime
    action: str
    entry_id: Optional[int]
    details: Optional[str]

    class Config:
        from_attributes = True


class RestoreSavedRequest(BaseModel):
    target: str
    filename: str


def validate_entry_dates(ordered, received, started, finished):
    pairs = [
        ("ordered", ordered, "received", received),
        ("received", received, "started", started),
        ("started", started, "finished", finished),
        ("ordered", ordered, "started", started),
        ("ordered", ordered, "finished", finished),
        ("received", received, "finished", finished),
    ]
    for earlier_name, earlier_val, later_name, later_val in pairs:
        if earlier_val and later_val and later_val < earlier_val:
            raise HTTPException(
                status_code=422,
                detail=f"'{later_name}' ({later_val}) cannot be earlier than '{earlier_name}' ({earlier_val}).",
            )


### ─── AUTH & PROFILE ROUTES ──────────────────────────────────────────
@app.post("/api/v1/register")
async def register(user: UserCreate, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).filter(User.username == user.username))
    if result.scalars().first():
        raise HTTPException(status_code=400, detail="Username taken")
    db.add(User(username=user.username, password_hash=get_password_hash(user.password)))
    await db.commit()
    return {"message": "User created successfully"}


@app.post("/api/v1/token")
async def login(form_data: OAuth2PasswordRequestForm = Depends(), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).filter(User.username == form_data.username))
    user = result.scalars().first()
    if not user or not verify_password(form_data.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Incorrect username or password")

    token = jwt.encode(
        {
            "sub": str(user.id),
            "ver": user.token_version or 1,
            "exp": datetime.now(timezone.utc) + timedelta(days=30),
        },
        SECRET_KEY,
        algorithm=ALGORITHM,
    )
    return {"access_token": token, "token_type": "bearer"}


@app.post("/api/v1/logout")
async def logout(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    current_user.token_version = (current_user.token_version or 1) + 1
    await db.commit()
    return {"status": "success", "message": "Logged out"}


@app.get("/api/v1/users/me", response_model=UserResponse)
async def get_me(current_user: User = Depends(get_current_user)):
    return current_user


@app.put("/api/v1/users/me")
async def update_profile(
    user_update: UserUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    update_data = user_update.dict(exclude_unset=True)
    changes = {}

    if "username" in update_data or "password" in update_data:
        if not update_data.get("current_password") or not verify_password(
            update_data["current_password"], current_user.password_hash
        ):
            raise HTTPException(status_code=400, detail="Current password is incorrect")
        if "password" in update_data and len(update_data["password"]) < 8:
            raise HTTPException(status_code=400, detail="New password must be at least 8 characters")
        current_user.token_version = (current_user.token_version or 1) + 1

    if "username" in update_data:
        result = await db.execute(select(User).filter(User.username == update_data["username"]))
        existing_user = result.scalars().first()
        if existing_user and existing_user.id != current_user.id:
            raise HTTPException(status_code=400, detail="Username is already taken")
        if current_user.username != update_data["username"]:
            changes["username"] = {"old": current_user.username, "new": update_data["username"]}
            current_user.username = update_data["username"]

    if "password" in update_data:
        current_user.password_hash = get_password_hash(update_data["password"])
        changes["password"] = {"old": "***", "new": "***"}

    for field in [
        "brand", "agency", "cylinder_number", "registered_name",
        "agency_location", "agency_number", "delivery_boy_name",
        "delivery_boy_number", "notes",
    ]:
        if field in update_data:
            old_val = getattr(current_user, field)
            new_val = update_data[field]
            if old_val != new_val:
                changes[field] = {"old": old_val, "new": new_val}
                setattr(current_user, field, new_val)

    if changes:
        db.add(
            AuditLog(
                user_id=current_user.id,
                action="UPDATE_PROFILE",
                entry_id=current_user.id,
                details=json.dumps(changes, default=str),
            )
        )
        await db.commit()
    else:
        await db.commit()

    return {"status": "success", "message": "Profile updated"}


### ─── API ROUTES (PROTECTED) ───────────────────────────────
@app.get("/api/v1/entries", response_model=List[EntryResponse])
async def get_all_entries(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    result = await db.execute(select(Entry).filter(Entry.user_id == current_user.id).order_by(Entry.ordered.desc()))
    return result.scalars().all()


@app.post("/api/v1/entries", response_model=EntryResponse)
async def create_entry(entry: EntryCreate, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    validate_entry_dates(entry.ordered, entry.received, entry.started, entry.finished)
    new_entry = Entry(**entry.dict(exclude_unset=True), user_id=current_user.id)
    db.add(new_entry)
    await db.commit()
    await db.refresh(new_entry)
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="CREATE",
            entry_id=new_entry.id,
            details=json.dumps(entry.dict(exclude_unset=True), default=str),
        )
    )
    await db.commit()
    return new_entry


@app.put("/api/v1/entries/{entry_id}", response_model=EntryResponse)
async def update_entry(
    entry_id: int,
    entry_data: EntryUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Entry).filter(Entry.id == entry_id, Entry.user_id == current_user.id))
    db_entry = result.scalars().first()
    if not db_entry:
        raise HTTPException(status_code=404, detail="Entry not found")

    old_data = {c.name: getattr(db_entry, c.name) for c in Entry.__table__.columns}
    for key, value in entry_data.dict(exclude_unset=True).items():
        setattr(db_entry, key, value)
    validate_entry_dates(db_entry.ordered, db_entry.received, db_entry.started, db_entry.finished)
    await db.commit()
    await db.refresh(db_entry)

    new_data = {c.name: getattr(db_entry, c.name) for c in Entry.__table__.columns}
    changes = {k: {"old": old_data[k], "new": new_data[k]} for k in new_data if old_data[k] != new_data[k] and k != "id"}

    if changes:
        db.add(
            AuditLog(
                user_id=current_user.id,
                action="UPDATE",
                entry_id=entry_id,
                details=json.dumps(changes, default=str),
            )
        )
        await db.commit()
    return db_entry


@app.delete("/api/v1/entries/{entry_id}")
async def delete_entry(entry_id: int, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    result = await db.execute(select(Entry).filter(Entry.id == entry_id, Entry.user_id == current_user.id))
    db_entry = result.scalars().first()
    if not db_entry:
        raise HTTPException(status_code=404, detail="Entry not found")

    old_data = {c.name: getattr(db_entry, c.name) for c in Entry.__table__.columns}
    old_file = resolve_receipt_file(db_entry.receipt_path)
    await db.delete(db_entry)
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="DELETE",
            entry_id=entry_id,
            details=json.dumps(old_data, default=str),
        )
    )
    await db.commit()

    if old_file and os.path.isfile(old_file):
        try:
            os.remove(old_file)
        except OSError:
            pass
    return {"status": "success"}


@app.get("/api/v1/audit", response_model=List[AuditLogResponse])
async def get_audit_logs(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    result = await db.execute(
        select(AuditLog)
        .filter(AuditLog.user_id == current_user.id)
        .order_by(AuditLog.timestamp.desc())
    )
    return result.scalars().all()


@app.get("/api/v1/entries/{entry_id}/receipt")
async def get_receipt(entry_id: int, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    result = await db.execute(select(Entry).filter(Entry.id == entry_id, Entry.user_id == current_user.id))
    db_entry = result.scalars().first()
    if not db_entry or not db_entry.receipt_path:
        raise HTTPException(status_code=404, detail="Receipt not found")

    file_path = resolve_receipt_file(db_entry.receipt_path)
    if not file_path or not os.path.isfile(file_path):
        raise HTTPException(status_code=404, detail="Receipt file missing on disk")
    return FileResponse(file_path)


@app.post("/api/v1/entries/{entry_id}/receipt", response_model=EntryResponse)
async def upload_receipt(
    entry_id: int,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Entry).filter(Entry.id == entry_id, Entry.user_id == current_user.id))
    db_entry = result.scalars().first()
    if not db_entry:
        raise HTTPException(status_code=404, detail="Entry not found")

    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in ALLOWED_RECEIPT_EXTS or (file.content_type and file.content_type not in ALLOWED_RECEIPT_MIMES):
        raise HTTPException(status_code=400, detail="Only JPG, PNG, WEBP, or PDF receipts are allowed.")

    contents = await file.read(MAX_RECEIPT_BYTES + 1)
    if len(contents) > MAX_RECEIPT_BYTES:
        raise HTTPException(status_code=413, detail="Receipt exceeds 10 MB limit.")

    safe_filename = f"receipt_{entry_id}_{datetime.now().strftime('%Y%m%d%H%M%S')}{ext}"
    file_path = os.path.join(RECEIPTS_DIR, safe_filename)
    with open(file_path, "wb") as f:
        f.write(contents)

    old_path = db_entry.receipt_path
    old_file = resolve_receipt_file(old_path)
    db_entry.receipt_path = safe_filename
    db.add(
        AuditLog(
            user_id=current_user.id,
            action="UPDATE",
            entry_id=entry_id,
            details=json.dumps({"receipt_path": {"old": old_path, "new": safe_filename}}),
        )
    )
    await db.commit()
    await db.refresh(db_entry)

    if old_file and old_file != os.path.realpath(file_path) and os.path.isfile(old_file):
        try:
            os.remove(old_file)
        except OSError:
            pass

    return db_entry


### ─── SYSTEM OPERATIONS ────────────────────────────────────
@app.post("/api/v1/backups/create")
async def trigger_backup(
    target: str = "app",
    current_user: User = Depends(get_current_user),
):
    if target not in ("app", "host"):
        raise HTTPException(status_code=400, detail="target must be 'app' or 'host'")
    info = await create_backup_snapshot(target)
    return {"status": "success", "target": target, **info}


@app.get("/api/v1/backups")
async def list_backups(current_user: User = Depends(get_current_user)):
    def scan(folder: str):
        if not os.path.isdir(folder):
            return []
        items = []
        for f in sorted(Path(folder).glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True):
            items.append({
                "filename": f.name,
                "size_bytes": f.stat().st_size,
                "receipts_count": _count_zip_attachments(str(f)),
                "created_at": datetime.fromtimestamp(f.stat().st_mtime).isoformat(),
            })
        return items

    return {
        "app_backups": await asyncio.to_thread(scan, APP_BACKUP_DIR),
        "host_mounted": os.path.isdir(HOST_BACKUP_DIR),
        "auto_schedule": AUTO_BACKUP_TIME if AUTO_BACKUP_ENABLED else None,
        "host_backups": await asyncio.to_thread(scan, HOST_BACKUP_DIR),
    }


@app.get("/api/v1/backups/download")
async def download_saved_backup(
    target: str,
    filename: str,
    current_user: User = Depends(get_current_user),
):
    file_path = _resolve_backup_file(target, filename)
    return FileResponse(
        file_path,
        media_type="application/zip",
        filename=os.path.basename(file_path),
    )


async def execute_restore_and_reboot(temp_extract_dir: str):
    await asyncio.sleep(1.0)
    try:
        await engine.dispose()
    except Exception:
        pass
    await asyncio.sleep(0.5)

    try:
        for old_file in ["util_data.db", "util_data.db-wal", "util_data.db-shm"]:
            old_path = os.path.join(DATA_DIR, old_file)
            bak_path = os.path.join(DATA_DIR, old_file + ".bak")
            if os.path.exists(old_path):
                if os.path.exists(bak_path):
                    try:
                        os.remove(bak_path)
                    except OSError:
                        pass
                try:
                    os.rename(old_path, bak_path)
                except OSError:
                    pass

        # Rotate existing receipts to receipts.bak so restored attachments match the snapshot cleanly
        receipts_bak = os.path.join(DATA_DIR, "receipts.bak")
        if os.path.exists(receipts_bak):
            shutil.rmtree(receipts_bak, ignore_errors=True)
        if os.path.exists(RECEIPTS_DIR):
            os.rename(RECEIPTS_DIR, receipts_bak)
        os.makedirs(RECEIPTS_DIR, exist_ok=True)

        for extracted_file in os.listdir(temp_extract_dir):
            source_path = os.path.join(temp_extract_dir, extracted_file)
            if extracted_file in DB_FILENAMES:
                shutil.move(source_path, os.path.join(DATA_DIR, extracted_file))
            else:
                shutil.move(source_path, os.path.join(RECEIPTS_DIR, extracted_file))
    finally:
        shutil.rmtree(temp_extract_dir, ignore_errors=True)
        os._exit(0)


@app.post("/api/v1/backups/restore")
async def restore_saved_backup(
    req: RestoreSavedRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
):
    zip_path = _resolve_backup_file(req.target, req.filename)
    temp_extract_dir = tempfile.mkdtemp(prefix="restore_", dir=DATA_DIR)
    try:
        receipts_restored = await asyncio.to_thread(_extract_backup_zip, zip_path, temp_extract_dir)
        background_tasks.add_task(execute_restore_and_reboot, temp_extract_dir)
        return {"status": "success", "receipts_restored": receipts_restored}
    except HTTPException:
        shutil.rmtree(temp_extract_dir, ignore_errors=True)
        raise
    except Exception as e:
        shutil.rmtree(temp_extract_dir, ignore_errors=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/v1/restore")
async def restore_backup(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
):
    if not (file.filename or "").lower().endswith(".zip"):
        raise HTTPException(status_code=400, detail="Must be a .zip file")

    contents = await file.read(MAX_RESTORE_BYTES + 1)
    if len(contents) > MAX_RESTORE_BYTES:
        raise HTTPException(status_code=413, detail="Backup file exceeds 100 MB limit.")

    temp_extract_dir = tempfile.mkdtemp(prefix="restore_", dir=DATA_DIR)
    temp_zip_path = os.path.join(temp_extract_dir, "upload.zip")

    try:
        with open(temp_zip_path, "wb") as f:
            f.write(contents)
        receipts_restored = await asyncio.to_thread(_extract_backup_zip, temp_zip_path, temp_extract_dir)
        os.remove(temp_zip_path)
        background_tasks.add_task(execute_restore_and_reboot, temp_extract_dir)
        return {"status": "success", "receipts_restored": receipts_restored}
    except HTTPException:
        shutil.rmtree(temp_extract_dir, ignore_errors=True)
        raise
    except Exception as e:
        shutil.rmtree(temp_extract_dir, ignore_errors=True)
        raise HTTPException(status_code=500, detail=str(e))


### ─── SERVE REACT FRONTEND ──────────────────────────────
static_dir = "/frontend_build"
if os.path.isdir(static_dir):
    app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")

    @app.exception_handler(404)
    async def fallback_to_index(request, exc):
        if request.url.path.startswith("/api/"):
            return JSONResponse(status_code=404, content={"detail": getattr(exc, "detail", "Not found")})
        return FileResponse(os.path.join(static_dir, "index.html"))
