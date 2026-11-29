"""
april/control_api.py
----------------------
API ของ Control Center ในแอป Mac (/api/*) — โครงเดียวกับหน้า "ระบบ" ของ Envy
  GET  /api/overview                ภาพรวม: งาน 24 ชม., การเรียกโมเดล, token, ความจำ, Ollama, cloud
  GET  /api/runs · POST /api/runs/{id}/cancel                    ประวัติงาน / หยุดงานที่กำลังทำ
  GET  /api/models · POST /api/models/check                      โมเดลในเครื่อง + cloud / ลองเรียก cloud ทุกตัว
  GET  /api/power · POST /api/power/unload · POST /api/power/clear  RAM + โมเดลที่ค้างใน Ollama
  GET  /api/events · GET /api/events/stream (SSE)                Log สด
  GET  /api/reminders?status= · DELETE /api/reminders/{id}       ตั้งเวลา
  POST /api/notes                                                 จดความจำเอง
  GET  /api/persona                                               ตัวตน + system prompt ที่ใช้จริง
  GET  /api/tools · POST /api/tools/{name}/run                    เครื่องมือในตัว + ทดลองรัน (ไม่ผ่านโมเดล)
  GET  /api/vision · POST /api/vision/frame · POST /api/vision/event · POST /api/vision/stopped
  GET  /api/vision/demand?wait= · DELETE /api/vision/watches/{id}   การมองเห็น (april/vision.py)
  GET  /api/profile · POST /api/profile · DELETE /api/profile/{id}   โปรไฟล์ส่วนตัวแบบมีหมวด
  GET  /api/privacy · POST /api/privacy/preview · POST /api/privacy/export · POST /api/privacy/wipe
                                                                  ความเป็นส่วนตัว: สถานะ, ทดลองปิดบัง, ส่งออก, ลบทั้งหมด
  GET  /api/config · GET /api/version
ค่าตั้งแก้ที่ไฟล์ .env (แอปเขียนให้) แล้วเริ่มเซิร์ฟเวอร์ใหม่
"""

import asyncio
import json
import time
from datetime import datetime, timedelta
from typing import Callable

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from april import __version__, observability, system_monitor
from april.agent.prompts import system_prompt
from april.config import settings
from april.memory.store import PROFILE_CATEGORIES, SHARE_LEVELS
from april.privacy import keys, redact
from april.llm.ollama import OllamaProvider
from april.tools.builtin import tz
from april.tools.registry import ToolContext
from april.vision import hub

STARTED = time.time()
_KEYS = ("ANTHROPIC_API_KEY", "OLLAMA_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY")


class NoteIn(BaseModel):
    text: str


class ProfileIn(BaseModel):
    category: str
    label: str
    value: str = ""
    share: str | None = None
    id: int | None = None


class PreviewIn(BaseModel):
    text: str


class WipeIn(BaseModel):
    confirm: str = ""


class UnloadIn(BaseModel):
    models: list[str]


class ToolRunIn(BaseModel):
    arguments: dict = {}


class VisionFrameIn(BaseModel):
    """ผลตรวจจับจากแอป Mac (Vision.swift) — jpeg = base64 ของภาพล่าสุด (ไม่บังคับ)"""
    model_config = {"extra": "allow"}
    jpeg: str | None = None
    width: int | None = None
    height: int | None = None
    people: int = 0
    faces: int = 0
    animals: list[str] = []
    objects: list[dict] = []
    scene: list[str] = []
    motion: float = 0.0
    mode: str = ""


class VisionEventIn(BaseModel):
    kind: str
    label: str = ""
    away_seconds: float | None = None
    jpeg: str | None = None
    width: int | None = None
    height: int | None = None


def _mask(key: str) -> str:
    return f"{key[:7]}…{key[-4:]}" if len(key) > 14 else ("ตั้งแล้ว" if key else "")


def register(app: FastAPI, get_agent: Callable) -> None:

    @app.get("/api/version")
    async def version():
        return {"version": __version__}

    @app.get("/api/overview")
    async def overview():
        agent = get_agent()
        since = time.time() - 86400
        totals = agent.router.totals()
        chain = [m.id for m in agent.router.plan(None)]
        ollama = {"online": False, "error": "ไม่ใช้"} if settings.is_api else await OllamaProvider().health()
        loaded = [m["name"] for m in await system_monitor.loaded_models()] if ollama.get("online") else []
        return {
            "edition": settings.edition, "uptime_seconds": round(time.time() - STARTED),
            "active_runs": len(agent.running),
            "runs_24h": agent.store.run_stats(since),
            "llm_calls": totals["calls"], "llm_errors": totals["errors"],
            "tokens": {"input": totals["input_tokens"], "output": totals["output_tokens"]},
            "tool_calls": len(agent.tools.recent),
            **agent.store.counts(),
            "ollama": {"online": ollama.get("online", False), "error": ollama.get("error"), "loaded": loaded,
                       "installed": len(ollama.get("models", []))},
            "cloud": {"default": settings.default_model, "chain": chain,
                      "ready": [m.id for m in agent.router.catalog.cloud if m.ready()],
                      "cooling": [m["id"] for m in agent.router.describe() if m.get("cooling")]},
            "announcements": agent.store.announcements(limit=5),
        }

    @app.get("/api/runs")
    async def runs(limit: int = 150):
        agent = get_agent()
        rows = agent.store.runs(min(limit, 500))
        for r in rows:   # งานที่ค้าง running แต่ไม่ได้ทำอยู่จริง (เซิร์ฟเวอร์เคยปิดกลางคัน)
            if r["status"] == "running" and r["id"] not in agent.running:
                r["status"] = "cancelled"
        return {"runs": rows}

    @app.post("/api/runs/{run_id}/cancel")
    async def cancel(run_id: str):
        if not get_agent().cancel(run_id):
            raise HTTPException(404, "งานนี้ไม่ได้ทำอยู่แล้ว")
        return {"ok": True}

    @app.get("/api/models")
    async def models():
        agent = get_agent()
        described = agent.router.describe()
        base = {"edition": settings.edition, "default": settings.default_model,
                "auto_order": agent.router.catalog.auto_order}
        if agent.router.catalog.local is None:      # AprilAPI — ไม่มีโมเดลในเครื่อง ไม่ถาม Ollama
            return {**base, "ollama": {"online": False, "error": "ไม่ใช้"}, "local": None, "cloud": described,
                    "unused": []}
        health = await OllamaProvider().health()
        installed = {}
        try:
            import httpx
            async with httpx.AsyncClient(base_url=settings.ollama_url, timeout=3.0) as client:
                for m in (await client.get("/api/tags")).json().get("models", []):
                    installed[m["name"]] = {"size": m.get("size"), **(m.get("details") or {})}
        except Exception:  # noqa: BLE001 — Ollama ปิดอยู่ก็ยังแสดง cloud ได้
            pass
        loaded = {m["name"] for m in await system_monitor.loaded_models()}
        local = next(d for d in described if d["local"])
        name = local["model"]
        local.update(installed=name in installed or f"{name}:latest" in installed, loaded=name in loaded,
                     info=installed.get(name) or installed.get(f"{name}:latest") or {})
        return {**base, "ollama": {"online": health.get("online", False), "error": health.get("error")},
                "local": local, "cloud": [d for d in described if not d["local"]],
                "unused": [{"name": n, "size": i.get("size")} for n, i in installed.items()
                           if n not in (name, f"{name}:latest")]}

    @app.post("/api/models/warm")
    async def warm():
        """โหลดโมเดลในเครื่องขึ้น RAM ไว้ก่อน (แอปเรียกทันทีที่ผู้ใช้เรียก April) — ไม่รอให้โหลดเสร็จ"""
        local = get_agent().router.catalog.local
        if local is None:
            return {"ok": True, "model": None}       # AprilAPI ไม่มีอะไรต้องโหลดขึ้น RAM

        async def load():
            try:
                import httpx
                async with httpx.AsyncClient(base_url=settings.ollama_url, timeout=120) as client:
                    await client.post("/api/generate", json={"model": local.model, "keep_alive": "30m"})
            except Exception as exc:  # noqa: BLE001 — โหลดล่วงหน้าไม่สำเร็จก็แค่ช้าลงตอนตอบ
                observability.log("warm_failed", level="warning", model=local.model, error=str(exc))

        asyncio.create_task(load())
        return {"ok": True, "model": local.model}

    @app.post("/api/models/check")
    async def check_models():
        await get_agent().router.probe()
        return await models()

    @app.get("/api/power")
    async def power():
        return await system_monitor.power()

    @app.post("/api/power/unload")
    async def unload(body: UnloadIn):
        return {"unloaded": await system_monitor.unload(body.models)}

    @app.post("/api/power/clear")
    async def clear():
        return await system_monitor.clear()

    @app.get("/api/events")
    async def events(limit: int = 300):
        return {"events": observability.recent(min(limit, 2000))}

    @app.get("/api/events/stream")
    async def events_stream():
        async def stream():
            q = observability.subscribe()
            try:
                while True:
                    try:
                        rec = await asyncio.wait_for(q.get(), 15)
                        yield f"data: {json.dumps(rec, ensure_ascii=False, default=str)}\n\n"
                    except asyncio.TimeoutError:
                        yield ": keep-alive\n\n"
            finally:
                observability.unsubscribe(q)
        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    @app.get("/api/reminders")
    async def reminders(status: str = "pending"):
        if status not in ("pending", "sent", "all"):
            raise HTTPException(400, "status ต้องเป็น pending / sent / all")
        return {"reminders": get_agent().store.reminders(status=status)}

    @app.delete("/api/reminders/{reminder_id}")
    async def cancel_reminder(reminder_id: int):
        if not get_agent().store.finish_reminder(reminder_id):
            raise HTTPException(404, "ไม่พบตัวเตือนที่ยังไม่ถึงเวลา")
        observability.log("reminder_cancelled", id=reminder_id)
        return {"ok": True}

    @app.post("/api/notes")
    async def add_note(body: NoteIn):
        if not body.text.strip():
            raise HTTPException(400, "ข้อความว่าง")
        return {"id": get_agent().store.add_note(body.text)}

    @app.get("/api/persona")
    async def persona():
        store = get_agent().store
        return {"name": settings.name, "owner_name": settings.owner_name, "language": settings.language,
                "particle": settings.particle, "timezone": settings.timezone,
                "system_prompt": system_prompt(store.notes(30), store.profile())}

    @app.get("/api/tools")
    async def tools():
        reg = get_agent().tools
        return {"tools": [{"name": t.name, "description": t.description, "parameters": t.parameters,
                           "action": t.action} for t in reg.tools.values()],
                "allow_actions": settings.allow_actions, "recent_calls": list(reg.recent)}

    @app.post("/api/tools/{name}/run")
    async def run_tool(name: str, body: ToolRunIn):
        agent = get_agent()
        if name not in agent.tools.tools:
            raise HTTPException(404, "ไม่มีเครื่องมือนี้")
        started = time.monotonic()
        ok, out = await agent.tools.call(name, body.arguments, ToolContext(store=agent.store, session_id="control-center",
                                                                          allow_actions=settings.allow_actions))
        observability.log("tool_test", level="info" if ok else "warning", name=name, arguments=body.arguments,
                          result=out[:200])
        return {"ok": ok, "result": out, "seconds": round(time.monotonic() - started, 3)}

    @app.get("/api/vision")
    async def vision():
        info = hub.describe()
        info["models"] = [{"id": m.id, "label": m.label or m.model, "local": m.local}
                          for m in get_agent().router.catalog.all() if m.vision and m.ready()]
        return info

    @app.post("/api/vision/frame")
    async def vision_frame(body: VisionFrameIn):
        return hub.update(body.model_dump())

    @app.post("/api/vision/event")
    async def vision_event(body: VisionEventIn):
        return await hub.event(body.model_dump())

    @app.post("/api/vision/stopped")
    async def vision_stopped():
        hub.stopped()
        return {"ok": True}

    @app.get("/api/vision/demand")
    async def vision_demand(wait: float = 25):
        return await hub.wait_demand(wait)

    @app.delete("/api/vision/watches/{watch_id}")
    async def vision_unwatch(watch_id: int):
        if not hub.remove_watch(watch_id):
            raise HTTPException(404, "ไม่พบสิ่งที่เฝ้าดูนี้")
        observability.log("vision_watch_removed", id=watch_id)
        return {"ok": True}

    # ------------------------------------------------------------------ ข้อมูลส่วนตัว
    @app.get("/api/profile")
    async def profile():
        return {"items": get_agent().store.profile(), "categories": PROFILE_CATEGORIES, "levels": list(SHARE_LEVELS)}

    @app.post("/api/profile")
    async def save_profile(body: ProfileIn):
        try:
            item_id = get_agent().store.set_profile(body.category, body.label, body.value, body.share, body.id)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"id": item_id}

    @app.delete("/api/profile/{item_id}")
    async def delete_profile(item_id: int):
        if not get_agent().store.delete_profile(item_id):
            raise HTTPException(404, "ไม่พบช่องนี้")
        return {"ok": True}

    @app.get("/api/privacy")
    async def privacy():
        store = get_agent().store
        items = store.profile()
        return {"edition": settings.edition, "app_name": settings.app_name,
                "encrypted": store.encrypted, "has_key": store.cipher is not None, "key_location": keys.where(),
                "redact": settings.redact, "vision_llm": settings.vision_llm_enabled,
                "vision_cloud": settings.vision_cloud, "db_path": store.path, "counts": store.counts(),
                "profile_levels": {lvl: sum(p["share"] == lvl for p in items) for lvl in SHARE_LEVELS},
                "cloud_models": [m.label or m.model for m in get_agent().router.catalog.cloud if m.ready()]}

    @app.post("/api/privacy/preview")
    async def privacy_preview(body: PreviewIn):
        """ข้อความนี้ถ้าส่งให้ cloud จะเห็นเป็นอะไร (ทดลองในแท็บความเป็นส่วนตัว)"""
        guard = redact.Redactor.for_cloud()
        return {"sent": guard.text(body.text) if guard else body.text,
                "found": [{"token": t, "value": v} for t, v in (guard.found.items() if guard else [])]}

    @app.post("/api/privacy/export")
    async def privacy_export():
        observability.log("privacy_export")
        return get_agent().store.export()

    @app.post("/api/privacy/wipe")
    async def privacy_wipe(body: WipeIn):
        if body.confirm != "ลบทั้งหมด":
            raise HTTPException(400, 'ต้องยืนยันด้วยข้อความ "ลบทั้งหมด"')
        counts = get_agent().store.wipe()
        cleared = observability.wipe()
        observability.log("privacy_wipe", **counts)
        return {"ok": True, "deleted": counts, "logs_cleared": cleared}

    @app.get("/api/config")
    async def config():
        agent = get_agent()
        now = datetime.now(tz())
        nxt = None
        if settings.briefing_time:
            hh, mm = (int(x) for x in settings.briefing_time.split(":"))
            nxt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if nxt <= now:
                nxt += timedelta(days=1)
        return {"name": settings.name, "owner_name": settings.owner_name, "language": settings.language,
                "timezone": settings.timezone, "default_model": settings.default_model,
                "edition": settings.edition, "app_name": settings.app_name,
                "local_model": agent.router.catalog.local.model if agent.router.catalog.local else None,
                "briefing_time": settings.briefing_time,
                "next_briefing": nxt.timestamp() if nxt else None, "allow_actions": settings.allow_actions,
                "checklist_enabled": settings.checklist_enabled, "notify_mac": settings.notify_mac,
                "host": settings.host, "port": settings.port, "api_token_set": bool(settings.api_token),
                "keys": {k: _mask(settings.key(k)) for k in _KEYS}, "data_dir": str(settings.data_dir),
                "vision_model": settings.vision_model, "vision_cloud": settings.vision_cloud,
                "vision_alerts": settings.vision_alerts}
