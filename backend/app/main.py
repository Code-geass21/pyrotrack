import asyncio
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
import io
import json
import logging
import os
import shutil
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

DATA_DIR = "/app/data"
RECEIPTS_DIR = os.path.join(DATA_DIR, "receipts")
os.makedirs(RECEIPTS_DIR, exist_ok=True)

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
    yield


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
@app.get("/api/v1/backup")
async def download_backup(current_user: User = Depends(get_current_user)):
    try:
        async with engine.connect() as conn:
            await conn.execute(text("PRAGMA wal_checkpoint(TRUNCATE);"))
            await conn.commit()
    except Exception:
        pass

    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zip_file:
        for db_file in ["util_data.db", "util_data.db-wal", "util_data.db-shm"]:
            db_path = os.path.join(DATA_DIR, db_file)
            if os.path.exists(db_path):
                zip_file.write(db_path, db_file)
        for root, _, files in os.walk(RECEIPTS_DIR):
            for file in files:
                file_path = os.path.join(root, file)
                zip_file.write(file_path, os.path.relpath(file_path, DATA_DIR))
    zip_buffer.seek(0)
    return Response(
        content=zip_buffer.getvalue(),
        media_type="application/x-zip-compressed",
        headers={"Content-Disposition": f"attachment; filename=pyrotrack_backup_{datetime.now().strftime('%Y%m%d%H%M%S')}.zip"},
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
            old_path, bak_path = os.path.join(DATA_DIR, old_file), os.path.join(DATA_DIR, old_file + ".bak")
            if os.path.exists(old_path):
                if os.path.exists(bak_path):
                    try:
                        os.remove(bak_path)
                    except Exception:
                        pass
                try:
                    os.rename(old_path, bak_path)
                except Exception:
                    pass

        for extracted_file in os.listdir(temp_extract_dir):
            source_path = os.path.join(temp_extract_dir, extracted_file)
            if extracted_file in DB_FILENAMES:
                shutil.move(source_path, os.path.join(DATA_DIR, extracted_file))
            else:
                shutil.move(source_path, os.path.join(RECEIPTS_DIR, extracted_file))
    finally:
        shutil.rmtree(temp_extract_dir, ignore_errors=True)
        os._exit(0)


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

        valid_db_found = False
        total_uncompressed = 0
        with zipfile.ZipFile(temp_zip_path, "r") as zip_ref:
            for info in zip_ref.infolist():
                total_uncompressed += info.file_size
                if total_uncompressed > MAX_RESTORE_BYTES * 2:
                    raise HTTPException(status_code=400, detail="Backup archive is too large.")
                filename = os.path.basename(info.filename)
                if not filename or filename.startswith("._"):
                    continue
                if filename in DB_FILENAMES:
                    if filename == "util_data.db":
                        valid_db_found = True
                    with zip_ref.open(info) as src, open(os.path.join(temp_extract_dir, filename), "wb") as dst:
                        shutil.copyfileobj(src, dst)
                elif info.filename.startswith("receipts/") or filename.startswith("receipt_"):
                    ext = os.path.splitext(filename)[1].lower()
                    if ext in ALLOWED_RECEIPT_EXTS:
                        with zip_ref.open(info) as src, open(os.path.join(temp_extract_dir, filename), "wb") as dst:
                            shutil.copyfileobj(src, dst)

        if not valid_db_found:
            raise HTTPException(status_code=400, detail="Invalid backup file: util_data.db not found.")

        os.remove(temp_zip_path)
        background_tasks.add_task(execute_restore_and_reboot, temp_extract_dir)
        return {"status": "success"}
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
