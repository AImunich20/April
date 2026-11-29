import re
import sqlite3

import pytest
from fastapi.testclient import TestClient

from april import observability
from april.agent.loop import Agent
from april.config import settings
from april.llm.catalog import Catalog, ModelEntry, load_catalog
from april.llm.router import Router
from april.llm.types import LLMResponse, ToolCall
from april.memory.store import Store
from april.privacy import redact
from april.privacy.crypto import LOCKED, Cipher
from april.vision import VisionHub, local_keys, local_seen
from conftest import FakeProvider, catalog, reply

KEY = bytes.fromhex("22" * 32)
SECRET = b"s" * 32


# ====================================================================== เข้ารหัส
def test_store_encrypts_secret_columns_on_disk(tmp_path):
    path = tmp_path / "a.db"
    s = Store(path, Cipher(KEY), encrypt=True)
    sid = s.ensure_session(None, "คุยเรื่องภาษี")
    s.add_messages(sid, [{"role": "user", "content": "เลขบัตร 1101700203450"}])
    s.add_note("บอสแพ้กุ้ง")
    s.set_profile("สุขภาพ", "แพ้ยา", "เพนิซิลลิน")
    s.add_reminder("กินยา", 1e10)
    s.announce("x", "หัวข้อ", "ข้อความลับ")
    raw = path.read_bytes()
    for plain in ("1101700203450", "แพ้กุ้ง", "เพนิซิลลิน", "กินยา", "ข้อความลับ", "คุยเรื่องภาษี"):
        assert plain.encode() not in raw
    # อ่านกลับได้ครบด้วยกุญแจเดิม
    s2 = Store(path, Cipher(KEY), encrypt=True)
    assert s2.messages(sid)[0]["content"] == "เลขบัตร 1101700203450"
    assert s2.notes()[0]["text"] == "บอสแพ้กุ้ง"
    assert s2.profile()[0]["value"] == "เพนิซิลลิน" and s2.profile()[0]["share"] == "mask"
    # กุญแจผิด = อ่านไม่ได้ แต่ไม่ล้ม
    wrong = Store(path, Cipher(bytes(32)), encrypt=True)
    assert wrong.notes()[0]["text"] == LOCKED and wrong.messages(sid)[0]["content"] == LOCKED


def test_existing_plaintext_is_migrated_both_ways(tmp_path):
    path = tmp_path / "b.db"
    plain = Store(path)
    plain.add_note("ข้อมูลเก่า 0812345678")
    enc = Store(path, Cipher(KEY), encrypt=True)
    assert enc.migrated == 1 and b"0812345678" not in path.read_bytes()
    assert enc.notes()[0]["text"] == "ข้อมูลเก่า 0812345678"
    back = Store(path, Cipher(KEY), encrypt=False)        # ปิดเข้ารหัส -> ถอดกลับเป็นข้อความ
    assert back.migrated == 1
    assert sqlite3.connect(path).execute("SELECT text FROM notes").fetchone()[0] == "ข้อมูลเก่า 0812345678"


def test_export_and_wipe(tmp_path):
    s = Store(tmp_path / "c.db", Cipher(KEY), encrypt=True)
    sid = s.ensure_session(None, "t")
    s.add_messages(sid, [{"role": "assistant", "content": "ok", "native": {"x": 1}}])
    s.add_note("n")
    s.set_profile("ครอบครัว", "แม่", "คุณสมศรี")
    data = s.export()
    assert data["notes"][0]["text"] == "n" and data["profile"][0]["value"] == "คุณสมศรี"
    assert data["sessions"][0]["messages"] == [{"role": "assistant", "content": "ok"}]
    counts = s.wipe()
    assert counts["notes"] == 1 and counts["profile"] == 1 and counts["messages"] == 1
    assert s.counts() == {"notes": 0, "sessions": 0, "reminders_pending": 0, "profile": 0}


def test_profile_upsert_and_levels(store):
    a = store.set_profile("ครอบครัว", "แม่", "คุณสมศรี")
    b = store.set_profile("ครอบครัว", "แม่", "คุณสมศรี ใจดี")          # ชื่อช่องเดิม = แก้
    assert a == b and store.profile()[0]["value"] == "คุณสมศรี ใจดี"
    store.set_profile("การเงิน", "บัญชี", "123-4-56789-0")
    assert {p["label"]: p["share"] for p in store.profile()} == {"แม่": "share", "บัญชี": "local"}
    with pytest.raises(ValueError):
        store.set_profile("อื่นๆ", "x", "y", share="public")


# ====================================================================== ปิดบังก่อนส่ง cloud
def test_detects_thai_pii_and_skips_lookalikes():
    r = Redactor = redact.Redactor(SECRET)
    out = r.text("บัตร 1-1017-00203-45-0 เบอร์ 081-234-5678 โทร +66 2 123 4567 อีเมล Boss@Mail.co.th "
                 "บัตรเครดิต 4111 1111 1111 1111 บัญชี 123-4-56789-0 เงินเดือน 45,000 บาท ปี 2568 "
                 "เลขสุ่ม 1234567890123")
    assert "<<IDCARD_" in out and "<<PHONE_" in out and "<<EMAIL_" in out and "<<CARD_" in out and "<<BANK_" in out
    assert out.count("<<PHONE_") == 2
    assert "45,000" in out and "2568" in out and "1234567890123" in out    # checksum ไม่ผ่าน = ไม่ใช่เลขบัตร
    assert "081-234-5678" not in out and "Boss@Mail.co.th" not in out
    assert Redactor.restore(out).startswith("บัตร 1-1017-00203-45-0 เบอร์ 081-234-5678")


def test_tokens_are_stable_and_keyed():
    a, b = redact.Redactor(SECRET), redact.Redactor(SECRET)
    assert a.text("081-234-5678") == b.text("0812345678") == b.text("+66 81 234 5678")
    assert redact.Redactor(b"other" * 7).text("0812345678") != a.text("0812345678")


def test_masked_profile_values_and_messages_shape():
    r = redact.Redactor(SECRET, masked=["99/1 ถนนสุขุมวิท", "สม"], patterns=False)
    msgs = [{"role": "system", "content": "ที่อยู่บ้าน: 99/1 ถนนสุขุมวิท"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "1", "name": "notify",
                                                                  "arguments": {"message": "ส่งที่ 99/1 ถนนสุขุมวิท"}}],
             "native": {"content": [{"type": "text", "text": "keep"}]}},
            {"role": "user", "content": "เบอร์ 0812345678 สมชาย"}]
    out = r.messages(msgs)
    assert "99/1" not in out[0]["content"] and "<<PRIVATE_" in out[0]["content"]
    assert "99/1" not in out[1]["tool_calls"][0]["arguments"]["message"]
    assert out[1]["native"] == msgs[1]["native"]                 # native ไม่แตะ
    assert out[2]["content"] == "เบอร์ 0812345678 สมชาย"           # patterns ปิด · ค่าสั้นกว่า 3 ตัวไม่ปิด
    assert msgs[0]["content"] == "ที่อยู่บ้าน: 99/1 ถนนสุขุมวิท"       # ของเดิมไม่ถูกแก้


def test_stream_restores_tokens_split_across_chunks():
    r = redact.Redactor(SECRET)
    tok = r.text("0812345678")
    got = []
    feed = r.stream(lambda kind, t: got.append(t))
    for chunk in ["โทร ", tok[:3], tok[3:9], tok[9:], " นะครับ <", "3"]:
        feed("token", chunk)
    res = LLMResponse(text=f"โทร {tok} นะครับ <3", tool_calls=[ToolCall("c", "notify", {"message": tok})])
    r.finish(res)
    assert "".join(got) == "โทร 0812345678 นะครับ <3"
    assert all("<<" not in g for g in got)
    assert res.text == "โทร 0812345678 นะครับ <3" and res.tool_calls[0].arguments == {"message": "0812345678"}


async def test_cloud_sees_tokens_user_and_tools_see_real_values(store, monkeypatch):
    monkeypatch.setattr(settings, "redact_cloud", "true")
    store.set_profile("ที่อยู่และการติดต่อ", "บ้าน", "88/8 ซอยลับ")          # หมวดนี้ = mask
    seen = {}

    def answer(entry, messages, tools):
        seen["sent"] = "\n".join(str(m.get("content")) for m in messages)
        phone = re.search(r"<<PHONE_[0-9a-f]{6}>>", messages[-1]["content"]).group(0)
        home = re.search(r"<<PRIVATE_[0-9a-f]{6}>>", messages[0]["content"]).group(0)   # โปรไฟล์ใน system prompt
        return reply(f"โทร {phone} แล้วไปที่ {home}")
    cloud = FakeProvider([answer])
    agent = Agent(store, Router(catalog(cloud_ready=True), providers={"fake_cloud": cloud, "fake_local": FakeProvider([])}))
    out = await agent.ask("เบอร์ร้านคือ 081-234-5678 ส่งของที่บ้านด้วย")
    assert "081-234-5678" not in seen["sent"] and "88/8 ซอยลับ" not in seen["sent"]
    assert out["text"].startswith("โทร 081-234-5678 แล้วไปที่ 88/8") and "ซอยลับ" in out["text"]
    saved = store.messages(out["session_id"])
    assert "081-234-5678" in saved[0]["content"]          # เก็บค่าจริงไว้บนเครื่อง


async def test_local_model_gets_real_values(store, monkeypatch):
    monkeypatch.setattr(settings, "redact_cloud", "true")
    local = FakeProvider([reply("ok")])
    agent = Agent(store, Router(catalog(), providers={"fake_local": local, "fake_cloud": FakeProvider([])}))
    await agent.ask("เบอร์ 0812345678")
    assert "0812345678" in local.calls[0]["messages"][-1]["content"]


def test_logs_are_scrubbed(monkeypatch):
    monkeypatch.setattr(settings, "redact_cloud", "true")
    observability.log("request_start", message="โทร 0812345678 อีเมล a@b.co")
    rec = observability.recent(1)[0]
    assert rec["data"]["message"] == "โทร <<PHONE>> อีเมล <<EMAIL>>"


# ====================================================================== AprilAPI
def test_api_edition_catalog_is_claude_only(monkeypatch):
    monkeypatch.setattr(settings, "edition", "api")
    cat = load_catalog()
    assert cat.local is None and {m.provider for m in cat.cloud} == {"anthropic"}
    assert settings.encrypt and settings.redact and not settings.vision_llm_enabled
    assert cat.chain("auto") == []                                      # ไม่มีคีย์ = ไม่มีตัวสำรองในเครื่อง
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    assert [m.id for m in cat.chain("claude-sonnet")] == ["claude-sonnet", "claude-opus", "claude-haiku"]
    assert [m.id for m in cat.chain("local")] == ["claude-opus", "claude-sonnet", "claude-haiku"]


async def test_api_edition_without_key_says_what_to_do():
    cloud = ModelEntry(id="claude", provider="fake_cloud", model="m", api_key_env="NOPE_KEY")
    router = Router(Catalog(local=None, cloud=[cloud], auto_order=["claude"]), providers={"fake_cloud": FakeProvider([])})
    res = await router.generate([{"role": "user", "content": "hi"}], [])
    assert not res.ok and router.plan(None) == []


def test_local_watch_matching():
    assert local_keys("บอกด้วยถ้าแมวขึ้นโต๊ะ") == {"cat"}
    assert local_keys("ถ้ามีคนเข้ามา") == {"person"}
    assert local_keys("tell me when a cup appears") >= {"obj:cup"}
    assert local_keys("บอกเมื่อผมยกมือ") == set()
    state = {"people": 1, "animals": ["Cat"], "objects": [{"label": "cup", "confidence": 0.9}]}
    assert local_seen({"cat"}, state) == "แมว" and local_seen({"obj:cup"}, state) == "วัตถุ: cup"
    assert local_seen({"dog"}, state) == ""


async def test_api_edition_watches_without_llm(monkeypatch):
    monkeypatch.setattr(settings, "edition", "api")
    monkeypatch.setattr(settings, "notify_mac", False)
    hub = VisionHub()
    hub.add_watch("แมว", 10)
    assert hub.update({"people": 0, "animals": [], "motion": 0.5})["say"] == [] and hub.watches
    said = hub.update({"people": 0, "animals": ["cat"], "motion": 0.5})["say"]
    assert not hub.watches and "แมว" in said[0]
    assert await hub._ask("x") is None                                   # ไม่มีภาพไป LLM เบื้องหลัง

    from april.tools.vision import watch_for
    assert (await watch_for("บอกเมื่อผมยกมือ")).startswith("ERROR")


# ====================================================================== API ของศูนย์ควบคุม
def test_privacy_endpoints(store, monkeypatch):
    from april.server import create_app
    monkeypatch.setattr(settings, "redact_cloud", "true")
    agent = Agent(store, Router(catalog(), providers={"fake_local": FakeProvider([]), "fake_cloud": FakeProvider([])}))
    with TestClient(create_app(agent, run_scheduler=False)) as c:
        assert c.post("/api/profile", json={"category": "ครอบครัว", "label": "แม่", "value": "คุณสมศรี"}).status_code == 200
        assert c.get("/api/profile").json()["items"][0]["label"] == "แม่"
        p = c.get("/api/privacy").json()
        assert p["counts"]["profile"] == 1 and p["redact"] is True
        prev = c.post("/api/privacy/preview", json={"text": "โทร 0812345678"}).json()
        assert prev["sent"].startswith("โทร <<PHONE_") and prev["found"][0]["value"] == "0812345678"
        assert c.post("/api/privacy/export").json()["profile"][0]["value"] == "คุณสมศรี"
        assert c.post("/api/privacy/wipe", json={"confirm": "nope"}).status_code == 400
        assert c.post("/api/privacy/wipe", json={"confirm": "ลบทั้งหมด"}).json()["deleted"]["profile"] == 1
        assert c.get("/api/profile").json()["items"] == []
        sp = c.get("/api/persona").json()["system_prompt"]
        assert "<<PHONE_ab12cd>>" in sp


def test_local_profile_items_never_reach_prompt(store):
    from april.agent.prompts import system_prompt
    store.set_profile("การเงิน", "PIN", "4321")
    store.set_profile("ครอบครัว", "แม่", "คุณสมศรี")
    sp = system_prompt([], store.profile())
    assert "คุณสมศรี" in sp and "4321" not in sp
