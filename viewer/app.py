"""FastAPI surface for the PKG viewer. Read-only; all data comes from GraphStore."""
from __future__ import annotations

import hashlib
import re
import threading
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from privpkg.card import CARD_NAME
from privpkg.portrait import MIME, PORTRAIT_FILES
from privpkg.provenance import ALL_LABELS
from viewer.card import empty_card, read_card
from viewer.detail import FOCUS_LIMIT, DetailView
from viewer.exposure import exposure
from viewer.finance import finance
from viewer.graph import MAX_DEPTH, SOURCES, GraphStore, UnknownPersona
from viewer.fs import normalise
from viewer.map import map_data
from viewer.picker import PickerUnavailable, pick_folder, picker_available
from viewer.policy import policy
from viewer.private import private_knowledge
from viewer.profile import portrait_path, profile
from viewer.rhythm import rhythm
from viewer.run import NotARun, RunInfo, is_flat_folder, load_persona, open_run, persona_dir, run_summary
from viewer.sensors import sensors
from viewer.social import social
from viewer.timeline import timeline

STATIC_DIR = Path(__file__).parent / "static"
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class _RunRequest(BaseModel):
    path: str


class _PickRequest(BaseModel):
    start: str | None = None


class _Session:
    """What the viewer currently shows: nothing, a flat output folder, or one persona of a run."""

    def __init__(self, flat_store: GraphStore | None) -> None:
        self.run: RunInfo | None = None
        self.store: GraphStore | None = flat_store
        self.persona: str | None = None
        self.detail: DetailView | None = DetailView(flat_store) if flat_store else None
        self.flat = flat_store is not None

    def set_flat(self, store: GraphStore) -> None:
        self.run, self.store, self.persona, self.detail, self.flat = None, store, None, DetailView(store), True

    def set_run(self, run: RunInfo) -> None:
        self.run, self.store, self.persona, self.detail, self.flat = run, None, None, None, False

    def set_persona(self, pid: str, store: GraphStore) -> None:
        self.persona, self.store, self.detail = pid, store, DetailView(store)


def _csv(value: str, allowed: tuple[str, ...] | None, what: str) -> list[str]:
    items = [v for v in value.split(",") if v]
    if not items:
        raise HTTPException(422, f"{what} must not be empty")
    if allowed is not None:
        bad = [v for v in items if v not in allowed]
        if bad:
            raise HTTPException(422, f"unknown {what}: {', '.join(bad)}")
    return items


def _sources(value: str) -> list[str]:
    """Validated ?sources= in SOURCES order (observed before private), so cache keys and source_of agree."""
    wanted = _csv(value, SOURCES, "sources")
    return [s for s in SOURCES if s in wanted]


def create_app(out_dir: Path | None = None, *, suggested_path: str | None = None) -> FastAPI:
    session = _Session(GraphStore(out_dir) if out_dir is not None else None)  # fails fast on bad files
    pick_lock = threading.Lock()
    app = FastAPI(title="PKG viewer", docs_url="/docs")
    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    def _store(persona: str | None = None) -> GraphStore:
        if session.store is None:
            raise HTTPException(409, "no persona loaded")
        if persona is not None and session.persona is not None and persona != session.persona:
            raise HTTPException(
                409, f"persona {persona} is not in the loaded run (loaded persona: {session.persona}); pick one from the list")
        return session.store

    def _persona(fn, persona, *args):
        store = _store(persona)
        try:
            return fn(store, persona, *args)
        except UnknownPersona as exc:
            raise HTTPException(404, f"unknown persona: {exc.args[0]}") from exc

    def _checked_path(path: str) -> Path:
        try:
            return normalise(path)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(403, "permission denied") from exc
        except OSError as exc:
            raise HTTPException(404, "no such folder") from exc

    def _open_run(path: Path) -> RunInfo:
        try:
            return open_run(path)
        except FileNotFoundError as exc:
            raise HTTPException(404, "no such folder") from exc
        except NotARun as exc:
            raise HTTPException(422, "no out/persona_* found here") from exc
        except PermissionError as exc:
            raise HTTPException(403, "permission denied") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    def _load_persona(run: RunInfo, pid: str) -> GraphStore:
        if pid not in run.personas:
            raise HTTPException(404, f"unknown persona: {pid}")
        try:
            return load_persona(run, pid)
        except FileNotFoundError as exc:
            raise HTTPException(422, str(exc)) from exc
        except UnknownPersona as exc:
            raise HTTPException(422, f"no llmp:LLMPersona named {pid} in its graphs") from exc

    @app.get("/session")
    def get_session():
        return {"run": run_summary(session.run) if session.run else None, "persona": session.persona,
                "flat": session.flat, "suggested_path": suggested_path, "picker": picker_available()}

    @app.post("/pick")
    async def post_pick(body: _PickRequest):
        if not pick_lock.acquire(blocking=False):
            raise HTTPException(409, "dialog already open")
        try:
            start = _checked_path(body.start) if body.start else None
            chosen = await run_in_threadpool(pick_folder, start)
        except PickerUnavailable as exc:
            raise HTTPException(503, "folder dialog unavailable") from exc
        finally:
            pick_lock.release()
        return {"path": str(chosen) if chosen else None}

    @app.post("/run")
    def post_run(body: _RunRequest):
        path = _checked_path(body.path)
        if is_flat_folder(path):   # a single generated persona folder, as when passed at startup
            try:
                store = GraphStore(path)   # nothing changes unless this succeeds
            except (FileNotFoundError, ValueError) as exc:
                raise HTTPException(422, str(exc)) from exc
            session.set_flat(store)
            return {"flat": True, "path": str(path), "personas": [p["id"] for p in store.personas()]}
        run = _open_run(path)   # nothing changes unless this succeeds
        session.set_run(run)
        return run_summary(run)

    @app.post("/run/persona/{pid}")
    def post_run_persona(pid: str):
        if session.run is None:
            if session.store is None:
                raise HTTPException(409, "no run loaded")
            try:   # flat mode: the preloaded store serves every persona, so only validate the id
                session.store._iri(pid)
            except UnknownPersona as exc:
                raise HTTPException(404, f"unknown persona: {pid}") from exc
            return {"persona": pid, "warnings": session.store.warnings}
        store = _load_persona(session.run, pid)
        session.set_persona(pid, store)
        return {"persona": pid, "warnings": store.warnings}

    @app.get("/persona/{pid}/card")
    def get_card(pid: str):
        store = _store(pid)
        try:
            private = private_knowledge(store, pid)
            card_dir = persona_dir(session.run, pid) if session.run else (
                store.out_dir / pid if store.out_dir is not None else None)   # flat folder: <out>/<pid>/
            local = card_dir.name if session.run and session.run.layout == "collection" else None
            card_file = card_dir / CARD_NAME if card_dir else None
            if card_file is not None and card_file.is_file():
                return {**read_card(card_file, pid, local=local), "available": True, "private": private}
            return {**empty_card(pid, card_dir, local), "available": False, "private": private}
        except UnknownPersona as exc:
            raise HTTPException(404, f"unknown persona: {exc.args[0]}") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/")
    def index():
        # Version the entry module by the content of every module so a stale cached script never matches.
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        digest = hashlib.sha256(b"".join(p.read_bytes() for p in sorted(STATIC_DIR.glob("*.js")))).hexdigest()[:12]
        html = html.replace('src="/static/main.js"', f'src="/static/main.js?v={digest}"')
        return HTMLResponse(html)

    @app.get("/personas")
    def personas():
        return session.store.personas() if session.store else []

    @app.get("/status")
    def status():
        available = session.store.provenance.available if session.store else False
        return {"provenance": available, "labels": list(ALL_LABELS)}

    @app.get("/focus")
    def focus(
        node: str = Query(..., description="instance IRI"),
        domain: str | None = Query(None),
        sources: str = Query(",".join(SOURCES)),
        offset: int = Query(0, ge=0),
        limit: int = Query(FOCUS_LIMIT, ge=1),
    ):
        srcs = _csv(sources, SOURCES, "sources")
        if domain is not None and domain not in ALL_LABELS:
            raise HTTPException(422, f"unknown domain: {domain}")
        _store()
        return session.detail.focus(node, srcs, domain, offset, limit)

    @app.get("/path")
    def path(node: str = Query(..., description="instance IRI"), sources: str = Query(",".join(SOURCES))):
        """The chain persona -> ... -> node, or empty lists when there is none."""
        srcs = _sources(sources)
        store = _store()
        pids = [p["id"] for p in store.personas()] if session.persona is None else [session.persona]
        found = session.detail.path_to(pids[0], node, srcs) if pids else None
        return found or {"nodes": [], "links": []}

    @app.get("/portrait/{persona}")
    def portrait(persona: str):
        path = portrait_path((st := _store(persona)).out_dir, persona, st.paths.portrait_dir)
        if path is None:
            raise HTTPException(404, "no portrait")
        mime = next(m for n, m in MIME.items() if PORTRAIT_FILES[n] == path.name)
        return FileResponse(path, media_type=mime)

    @app.get("/profile")
    def get_profile(persona: str = Query(...), sources: str = Query(",".join(SOURCES))):
        return _persona(profile, persona, _sources(sources))

    @app.get("/policy")
    def get_policy(persona: str = Query(...), sources: str = Query(",".join(SOURCES))):
        try:
            return _persona(policy, persona, _sources(sources))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/timeline")
    def get_timeline(persona: str = Query(...), start: str | None = Query(None, alias="from"),
                     end: str | None = Query(None, alias="to")):
        for value in (start, end):
            if value is not None and not _ISO_DATE.match(value):
                raise HTTPException(422, f"bad date (YYYY-MM-DD): {value}")
        return _persona(timeline, persona, start, end)

    @app.get("/map")
    def get_map(persona: str = Query(...), sources: str = Query(",".join(SOURCES))):
        return _persona(map_data, persona, _sources(sources))

    @app.get("/sensors")
    def get_sensors(persona: str = Query(...), sources: str = Query(",".join(SOURCES))):
        return _persona(sensors, persona, _sources(sources))

    @app.get("/rhythm")
    def get_rhythm(persona: str = Query(...), sources: str = Query(",".join(SOURCES))):
        return _persona(rhythm, persona, _sources(sources))

    @app.get("/finance")
    def get_finance(persona: str = Query(...), sources: str = Query(",".join(SOURCES))):
        return _persona(finance, persona, _sources(sources))

    @app.get("/social")
    def get_social(persona: str = Query(...), sources: str = Query(",".join(SOURCES))):
        return _persona(social, persona, _sources(sources))

    @app.get("/exposure")
    def get_exposure(persona: str = Query(...)):
        return _persona(exposure, persona)

    @app.get("/stats")
    def stats(personas: str = Query(...), depth: int = Query(2, ge=1, le=MAX_DEPTH)):
        pids = _csv(personas, None, "personas")
        store = _store()
        for pid in pids:
            _store(pid)
        try:
            return store.stats(pids, depth)
        except UnknownPersona as exc:
            raise HTTPException(404, f"unknown persona: {exc.args[0]}") from exc

    @app.post("/reload")
    def reload():
        def summary(run):
            return run_summary(run) if run else None
        if session.run is None:
            if session.store is None:
                raise HTTPException(409, "nothing loaded")
            session.store.load()   # swaps graphs in place and clears the store caches
            return {"run": None, "persona": None}
        run = _open_run(session.run.path)
        if session.persona is None:
            session.run = run   # keeps no persona; new persona folders appear in the summary
            return {"run": summary(run), "persona": None}
        store = _load_persona(run, session.persona)
        session.run = run
        session.set_persona(session.persona, store)
        return {"run": summary(run), "persona": session.persona}

    # no-cache still allows ETag/Last-Modified revalidation, but a rebuilt file is always picked up.
    @app.middleware("http")
    async def no_cache_static(request, call_next):
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    return app
