"""Opaque sessions for guest and registered research workspaces."""

import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from contextlib import closing
from contextvars import ContextVar
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

router = APIRouter()
owner: ContextVar[str] = ContextVar("workspace")
COOKIE = "scholar_session"
LIFETIME = 30 * 86400


def database() -> Path:
    return Path(os.environ.get("SCHOLARBENCH_DB", "scholarbench.sqlite3"))


def workspace_path() -> Path:
    base = database()
    directory = base.with_name(base.name + ".workspaces")
    directory.mkdir(exist_ok=True)
    return directory / (owner.get() + ".sqlite3")


def accounts() -> sqlite3.Connection:
    db = sqlite3.connect(database())
    db.executescript("""
        CREATE TABLE IF NOT EXISTS accounts (
            username TEXT PRIMARY KEY, workspace TEXT UNIQUE NOT NULL,
            salt BLOB NOT NULL, digest BLOB NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sessions (
            digest TEXT PRIMARY KEY, workspace TEXT NOT NULL, expires INTEGER NOT NULL
        );
    """)
    return db


def fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue(db: sqlite3.Connection, workspace: str) -> str:
    token = secrets.token_hex(32)
    db.execute("DELETE FROM sessions WHERE expires <= unixepoch()")
    db.execute("INSERT INTO sessions VALUES (?, ?, ?)",
               (fingerprint(token), workspace, int(time.time()) + LIFETIME))
    return token


def resolve(token: str) -> tuple[str, str | None, str | None]:
    with closing(accounts()) as db, db:
        row = db.execute("""
            SELECT sessions.workspace, username FROM sessions LEFT JOIN accounts USING (workspace)
            WHERE sessions.digest = ? AND expires > unixepoch()
        """, (fingerprint(token),)).fetchone()
        if row:
            return row[0], row[1], None
        workspace = secrets.token_hex(16)
        return workspace, None, issue(db, workspace)


async def session(request: Request, call_next):
    if request.url.path == "/health":
        return await call_next(request)
    token = request.cookies.get(COOKIE, "")
    workspace, request.state.username, fresh = await run_in_threadpool(resolve, token)
    request.state.token = fresh or token
    marker = owner.set(workspace)
    try:
        response = await call_next(request)
        response.headers["Cache-Control"] = "private, no-store"
        if request.state.token != token:
            response.set_cookie(COOKIE, request.state.token, max_age=LIFETIME,
                                httponly=True, secure=request.url.scheme == "https", samesite="lax")
        return response
    finally:
        owner.reset(marker)


class Credentials(BaseModel):
    username: str = Field(pattern=r"^[a-zA-Z0-9_-]{3,40}$")
    password: str = Field(min_length=12, max_length=256)
    create_account: bool = False


def derive(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=3, maxmem=64*1024**2)


@router.post("/research/account")
def account(request: Request, credentials: Credentials) -> dict:
    if request.state.username:
        raise HTTPException(409, "Sign out before switching accounts.")
    name = credentials.username.lower()
    with closing(accounts()) as db, db:
        if credentials.create_account:
            salt = secrets.token_bytes(16)
            workspace = owner.get()
            digest = derive(credentials.password, salt)
            try:
                db.execute("INSERT INTO accounts VALUES (?, ?, ?, ?)", (name, workspace, salt, digest))
            except sqlite3.IntegrityError as exc:
                raise HTTPException(409, "Account already exists. Try signing in.") from exc
        else:
            row = db.execute("SELECT workspace, salt, digest FROM accounts WHERE username = ?", (name,)).fetchone()
            digest = derive(credentials.password, row[1] if row else bytes(16))
            if not row or not hmac.compare_digest(digest, row[2]):
                raise HTTPException(401, "Incorrect username or password.")
            workspace = row[0]
        db.execute("DELETE FROM sessions WHERE digest = ?", (fingerprint(request.state.token),))
        request.state.token = issue(db, workspace)
    return {"username": name}


@router.post("/research/logout")
def logout(request: Request) -> dict:
    with closing(accounts()) as db, db:
        db.execute("DELETE FROM sessions WHERE digest = ?", (fingerprint(request.state.token),))
        request.state.token = issue(db, secrets.token_hex(16))
    return {"username": None}
