import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from secrets import compare_digest
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException, Query, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

VERSION = os.environ.get("DEMO_VERSION", "v1")
ADMIN_KEY = os.environ.get("DEMO_WRITE_KEY", "")
UI = Path(__file__).with_name("index.html")
AFTER_MAX = 2**53 - 1


@asynccontextmanager
async def lifespan(app):
    url = os.environ.get("DATABASE_URL")
    app.state.pool = None
    if url:
        app.state.pool = AsyncConnectionPool(
            url, min_size=0, max_size=4, timeout=4, open=False,
            kwargs={"row_factory": dict_row, "prepare_threshold": None, "connect_timeout": 3},
        )
        await app.state.pool.open()
    try:
        yield
    finally:
        if app.state.pool:
            await app.state.pool.close()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


class Event(BaseModel):
    event_id: UUID
    progress: int = Field(ge=0, le=100)


@app.get("/")
async def index():
    return FileResponse(UI, headers={"Cache-Control": "no-store"})


@app.get("/healthz")
async def health(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"release": VERSION}


@app.post("/jobs/{job_id}/events")
async def add_event(job_id: UUID, event: Event, x_demo_write_key: str = Header(default="")):
    if not ADMIN_KEY or not compare_digest(x_demo_write_key.encode(), ADMIN_KEY.encode()):
        raise HTTPException(401, "Use the demo write key")
    if not app.state.pool:
        raise HTTPException(503, "Database not attached")
    async with app.state.pool.connection() as conn:
        async with conn.transaction():
            await conn.execute(
                "INSERT INTO progress_jobs (id) VALUES (%s) ON CONFLICT DO NOTHING", (job_id,)
            )
            row = await (await conn.execute(
                "SELECT last_sequence FROM progress_jobs WHERE id = %s FOR UPDATE", (job_id,)
            )).fetchone()
            existing = await (await conn.execute(
                "SELECT sequence, progress FROM progress_events WHERE job_id = %s AND event_id = %s",
                (job_id, event.event_id),
            )).fetchone()
            if existing:
                if existing["progress"] != event.progress:
                    raise HTTPException(409, "This event ID already has a different value")
                return existing
            seq = row["last_sequence"] + 1
            await conn.execute(
                "INSERT INTO progress_events VALUES (%s, %s, %s, %s)",
                (job_id, seq, event.event_id, event.progress),
            )
            await conn.execute("UPDATE progress_jobs SET last_sequence = %s WHERE id = %s", (seq, job_id))
            return {"sequence": seq, "progress": event.progress}


@app.websocket("/jobs/{job_id}/stream")
async def stream(socket: WebSocket, job_id: UUID, after: int = Query(default=0, ge=0, le=AFTER_MAX)):
    # Read-only synthetic demo. A real job stream must authorize the user and job before accepting.
    if not app.state.pool:
        await socket.close(code=1013)
        return
    await socket.accept()
    halt = asyncio.Event()

    async def receive_close():
        while True:
            if (await socket.receive())["type"] == "websocket.disconnect":
                halt.set()
                return

    watcher = asyncio.create_task(receive_close())
    clock = asyncio.get_running_loop()
    deadline = clock.time() + 20
    try:
        await socket.send_json({"kind": "hello", "release": VERSION})
        while not halt.is_set():
            async with app.state.pool.connection() as conn:
                rows = await (await conn.execute(
                    "SELECT sequence, progress FROM progress_events "
                    "WHERE job_id = %s AND sequence > %s ORDER BY sequence LIMIT 100",
                    (job_id, after),
                )).fetchall()
            for row in rows:
                await socket.send_json({"kind": "event", **row})
                after = row["sequence"]
            if clock.time() >= deadline:
                await socket.send_json({"kind": "heartbeat"})
                deadline = clock.time() + 20
            if len(rows) < 100:
                try:
                    await asyncio.wait_for(halt.wait(), timeout=0.5)
                except TimeoutError:
                    pass
    except WebSocketDisconnect:
        pass
    except Exception:
        if not halt.is_set():
            await socket.close(code=1013)
        raise
    finally:
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)
