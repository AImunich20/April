"""
april/memory/store.py
-----------------------
ที่เก็บถาวรของ April (SQLite ไฟล์เดียว: data/april.db)
  sessions / messages   บทสนทนา (ข้อความรูปแบบกลางของ llm/types.py เก็บเป็น JSON)
  notes                 ความจำระยะยาวเรื่องเจ้านาย (ความชอบ คนรอบตัว สิ่งที่สั่งไว้)
  profile               โปรไฟล์ส่วนตัวแบบมีหมวด — แต่ละช่องเลือกได้ว่า ส่งให้โมเดล / ปิดบัง / เก็บในเครื่องเท่านั้น
  reminders             ตัวเตือนที่ตั้งไว้ (scheduler.py ตรวจและแจ้งเมื่อถึงเวลา)
  announcements         ข้อความที่ April แจ้งเองโดยไม่มีคนถาม (เตือน, สรุปประจำวัน)

ค้นความจำด้วยคำที่ตรงกัน (ใน Python) แทน FTS5 — FTS5 ตัดคำไทยไม่ได้ (ไทยไม่มีช่องว่างระหว่างคำ)

เข้ารหัส (privacy/crypto.py — เปิดเป็นค่าเริ่มต้นใน AprilAPI): ช่องที่เป็นเนื้อหาส่วนตัว (_SECRET) เข้ารหัสทีละช่อง
ส่วนตัวเลข/เวลา/สถานะไม่เข้ารหัส (ใช้เรียงและนับใน SQL) · เปิด/ปิดแล้วข้อมูลเก่าถูกแปลงให้ตอนเปิดฐานข้อมูล
"""

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from april.privacy.crypto import LOCKED, Cipher, is_encrypted

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, title TEXT, created REAL, updated REAL);
CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY, session_id TEXT, data TEXT, created REAL);
CREATE INDEX IF NOT EXISTS messages_session ON messages(session_id, id);
CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY, text TEXT, created REAL);
CREATE TABLE IF NOT EXISTS profile (id INTEGER PRIMARY KEY, category TEXT, label TEXT, value TEXT,
                                    share TEXT DEFAULT 'share', updated REAL);
CREATE TABLE IF NOT EXISTS reminders (id INTEGER PRIMARY KEY, text TEXT, due_at REAL, created REAL,
                                      done INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS announcements (id INTEGER PRIMARY KEY, kind TEXT, title TEXT, text TEXT, created REAL,
                                          read INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, session_id TEXT, message TEXT, status TEXT, model TEXT,
                                 tools TEXT, error TEXT, answer TEXT, input_tokens INTEGER, output_tokens INTEGER,
                                 voice INTEGER, started REAL, finished REAL);
CREATE INDEX IF NOT EXISTS runs_started ON runs(started);
"""

# ช่องที่เป็นเนื้อหาส่วนตัว -> เข้ารหัส
_SECRET = {"sessions": ("title",), "messages": ("data",), "notes": ("text",), "profile": ("label", "value"),
           "reminders": ("text",), "announcements": ("title", "text"), "runs": ("message", "answer", "error")}

# หมวดของโปรไฟล์ -> ค่าเริ่มต้นว่าส่งให้โมเดลได้แค่ไหน
#   share = ส่งให้โมเดลตามจริง · mask = โมเดลเห็นเป็นรหัส (เครื่องมือได้ค่าจริง) · local = ไม่ออกจากเครื่องเลย
PROFILE_CATEGORIES = {"ตัวตน": "share", "ครอบครัว": "share", "ที่อยู่และการติดต่อ": "mask", "สุขภาพ": "mask",
                      "การเงิน": "local", "งาน": "share", "ความชอบ": "share", "อื่นๆ": "share"}
SHARE_LEVELS = ("share", "mask", "local")


class Store:
    def __init__(self, path: Path | str, cipher: Cipher | None = None, encrypt: bool = False):
        """cipher = กุญแจสำหรับอ่าน/เขียนช่องที่เข้ารหัส · encrypt = เขียนใหม่แบบเข้ารหัส (และแปลงข้อมูลเก่า)
        encrypt=False แต่มี cipher = ถอดรหัสข้อมูลเก่ากลับเป็นข้อความธรรมดา (ปิดการเข้ารหัส)"""
        if encrypt and cipher is None:
            raise ValueError("เปิดการเข้ารหัสต้องมีกุญแจ")
        self.path = str(path)
        if self.path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self.cipher = cipher
        self.encrypted = encrypt
        with self._lock:
            self._db.execute("PRAGMA secure_delete = ON")     # ลบแล้วเขียนทับด้วยศูนย์ ไม่เหลือข้อความเก่าในไฟล์
            self._db.executescript(_SCHEMA)
        self._migrate()

    # ------------------------------------------------------------------ เข้ารหัส
    def _e(self, value):
        if value is None or not self.encrypted:
            return value
        return self.cipher.encrypt(str(value))

    def _d(self, value):
        if not is_encrypted(value):
            return value
        return self.cipher.decrypt(value) if self.cipher else LOCKED

    def _row(self, table: str, row: sqlite3.Row) -> dict:
        d = dict(row)
        for col in _SECRET.get(table, ()):
            if col in d:
                d[col] = self._d(d[col])
        return d

    def _migrate(self) -> None:
        """แปลงข้อมูลเก่าให้ตรงกับโหมดปัจจุบัน: เปิดเข้ารหัส -> เข้ารหัสที่ยังเป็นข้อความ · ปิด -> ถอดกลับ"""
        if self.cipher is None:
            return
        changed = 0
        with self._lock:
            for table, cols in _SECRET.items():
                for row in self._db.execute(f"SELECT id, {', '.join(cols)} FROM {table}").fetchall():
                    updates = {}
                    for col in cols:
                        v = row[col]
                        if v is None:
                            continue
                        if self.encrypted and not is_encrypted(v):
                            updates[col] = self.cipher.encrypt(v)
                        elif not self.encrypted and is_encrypted(v):
                            plain = self.cipher.decrypt(v)
                            if plain != LOCKED:
                                updates[col] = plain
                    if updates:
                        sets = ", ".join(f"{c} = ?" for c in updates)
                        self._db.execute(f"UPDATE {table} SET {sets} WHERE id = ?", (*updates.values(), row["id"]))
                        changed += 1
            self._db.commit()
            if changed and self.path != ":memory:":
                self._db.execute("VACUUM")      # ข้อความธรรมดาที่ค้างในหน้าว่างของไฟล์ถูกล้างออก
        self.migrated = changed

    def _q(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            cur = self._db.execute(sql, args)
            rows = cur.fetchall()
            self._db.commit()
            return rows

    def _insert(self, sql: str, args: tuple) -> int:
        with self._lock:
            cur = self._db.execute(sql, args)
            self._db.commit()
            return cur.lastrowid

    # ------------------------------------------------------------------ sessions
    def ensure_session(self, session_id: str | None, title: str = "") -> str:
        if session_id and self._q("SELECT 1 FROM sessions WHERE id = ?", (session_id,)):
            return session_id
        sid = session_id or uuid.uuid4().hex[:12]
        now = time.time()
        self._q("INSERT INTO sessions VALUES (?, ?, ?, ?)", (sid, self._e(title[:80]), now, now))
        return sid

    def sessions(self, limit: int = 50) -> list[dict]:
        rows = self._q("SELECT * FROM sessions ORDER BY updated DESC LIMIT ?", (limit,))
        return [self._row("sessions", r) for r in rows]

    def delete_session(self, session_id: str) -> None:
        self._q("DELETE FROM messages WHERE session_id = ?", (session_id,))
        self._q("DELETE FROM sessions WHERE id = ?", (session_id,))

    def add_messages(self, session_id: str, messages: list[dict]) -> None:
        now = time.time()
        with self._lock:
            self._db.executemany("INSERT INTO messages (session_id, data, created) VALUES (?, ?, ?)",
                                 [(session_id, self._e(json.dumps(m, ensure_ascii=False)), now) for m in messages])
            self._db.execute("UPDATE sessions SET updated = ? WHERE id = ?", (now, session_id))
            self._db.commit()

    def _load(self, data: str) -> dict:
        text = self._d(data)
        if text == LOCKED:
            return {"role": "user", "content": LOCKED}
        return json.loads(text)

    def messages(self, session_id: str, limit: int | None = None) -> list[dict]:
        if limit:
            rows = self._q("SELECT data FROM (SELECT id, data FROM messages WHERE session_id = ? ORDER BY id DESC "
                           "LIMIT ?) ORDER BY id", (session_id, limit))
        else:
            rows = self._q("SELECT data FROM messages WHERE session_id = ? ORDER BY id", (session_id,))
        return [self._load(r["data"]) for r in rows]

    def history(self, session_id: str, limit: int) -> list[dict]:
        """ข้อความล่าสุดสำหรับส่งให้โมเดล — เริ่มที่ข้อความ user เสมอ (ไม่ตัดกลางคู่ เรียกเครื่องมือ/ผลเครื่องมือ)"""
        msgs = self.messages(session_id, limit)
        start = next((i for i, m in enumerate(msgs) if m.get("role") == "user"), len(msgs))
        return msgs[start:]

    # ------------------------------------------------------------------ notes
    def add_note(self, text: str) -> int:
        return self._insert("INSERT INTO notes (text, created) VALUES (?, ?)", (self._e(text.strip()), time.time()))

    def notes(self, limit: int = 50) -> list[dict]:
        return [self._row("notes", r) for r in self._q("SELECT * FROM notes ORDER BY id DESC LIMIT ?", (limit,))]

    def search_notes(self, query: str, limit: int = 8) -> list[dict]:
        terms = [t for t in query.lower().split() if len(t) >= 2] or [query.lower().strip()]
        scored = []
        for note in self.notes(500):
            text = note["text"].lower()
            score = sum(t in text for t in terms)
            if score:
                scored.append((score, note["id"], note))
        return [n for _, _, n in sorted(scored, key=lambda x: (-x[0], -x[1]))[:limit]]

    def delete_note(self, note_id: int) -> bool:
        found = bool(self._q("SELECT 1 FROM notes WHERE id = ?", (note_id,)))
        self._q("DELETE FROM notes WHERE id = ?", (note_id,))
        return found

    # ------------------------------------------------------------------ profile
    def profile(self) -> list[dict]:
        rows = [self._row("profile", r) for r in self._q("SELECT * FROM profile ORDER BY category, id")]
        order = list(PROFILE_CATEGORIES)
        return sorted(rows, key=lambda p: (order.index(p["category"]) if p["category"] in order else len(order), p["id"]))

    def set_profile(self, category: str, label: str, value: str, share: str | None = None,
                    item_id: int | None = None) -> int:
        """เพิ่ม/แก้ช่องโปรไฟล์ — หมวด+ชื่อช่องเดิม (ไม่สนตัวพิมพ์) = แก้ค่าเดิม · share ไม่ระบุ = ตามหมวด/ค่าเดิม"""
        category = category.strip() or "อื่นๆ"
        label, value = label.strip(), value.strip()
        if not label:
            raise ValueError("ต้องมีชื่อช่อง")
        if share is not None and share not in SHARE_LEVELS:
            raise ValueError(f"share ต้องเป็นหนึ่งใน {SHARE_LEVELS}")
        existing = next((p for p in self.profile() if p["id"] == item_id or
                         (item_id is None and p["category"] == category and p["label"].lower() == label.lower())), None)
        now = time.time()
        if existing:
            share = share or existing["share"]
            self._q("UPDATE profile SET category = ?, label = ?, value = ?, share = ?, updated = ? WHERE id = ?",
                    (category, self._e(label), self._e(value), share, now, existing["id"]))
            return existing["id"]
        share = share or PROFILE_CATEGORIES.get(category, "share")
        return self._insert("INSERT INTO profile (category, label, value, share, updated) VALUES (?, ?, ?, ?, ?)",
                            (category, self._e(label), self._e(value), share, now))

    def delete_profile(self, item_id: int) -> bool:
        found = bool(self._q("SELECT 1 FROM profile WHERE id = ?", (item_id,)))
        self._q("DELETE FROM profile WHERE id = ?", (item_id,))
        return found

    # ------------------------------------------------------------------ reminders
    def add_reminder(self, text: str, due_at: float) -> int:
        return self._insert("INSERT INTO reminders (text, due_at, created) VALUES (?, ?, ?)",
                            (self._e(text.strip()), due_at, time.time()))

    def reminders(self, include_done: bool = False, status: str | None = None) -> list[dict]:
        """status: pending (ยังไม่ถึงเวลา) · sent (แจ้งแล้ว/ยกเลิก) · all — ไม่ระบุ = ตาม include_done"""
        where = {"pending": " WHERE done = 0", "sent": " WHERE done = 1", "all": ""}.get(
            status or ("all" if include_done else "pending"), " WHERE done = 0")
        order = " ORDER BY due_at" + (" DESC" if status == "sent" else "")
        return [self._row("reminders", r) for r in self._q("SELECT * FROM reminders" + where + order)]

    def due_reminders(self, now: float | None = None) -> list[dict]:
        return [self._row("reminders", r) for r in
                self._q("SELECT * FROM reminders WHERE done = 0 AND due_at <= ? ORDER BY due_at", (now or time.time(),))]

    def finish_reminder(self, reminder_id: int) -> bool:
        found = bool(self._q("SELECT 1 FROM reminders WHERE id = ? AND done = 0", (reminder_id,)))
        self._q("UPDATE reminders SET done = 1 WHERE id = ?", (reminder_id,))
        return found

    # ------------------------------------------------------------------ runs (ประวัติงาน — แท็บ "งาน" ของ Control Center)
    def start_run(self, run_id: str, session_id: str, message: str, voice: bool) -> None:
        self._q("INSERT OR REPLACE INTO runs (id, session_id, message, status, voice, started) VALUES (?, ?, ?, ?, ?, ?)",
                (run_id, session_id, self._e(message[:500]), "running", int(voice), time.time()))

    def finish_run(self, run_id: str, status: str, *, model: str | None = None, tools: list[str] | None = None,
                   error: str | None = None, answer: str = "", usage: dict | None = None) -> None:
        usage = usage or {}
        self._q("UPDATE runs SET status = ?, model = ?, tools = ?, error = ?, answer = ?, input_tokens = ?, "
                "output_tokens = ?, finished = ? WHERE id = ?",
                (status, model, json.dumps(tools or [], ensure_ascii=False), self._e(error), self._e(answer[:2000]),
                 usage.get("input_tokens"), usage.get("output_tokens"), time.time(), run_id))

    def runs(self, limit: int = 150) -> list[dict]:
        out = []
        for r in self._q("SELECT * FROM runs ORDER BY started DESC LIMIT ?", (limit,)):
            d = self._row("runs", r)
            d["tools"] = json.loads(d["tools"] or "[]")
            d["duration_seconds"] = round(d["finished"] - d["started"], 2) if d["finished"] else None
            out.append(d)
        return out

    def run_stats(self, since: float) -> dict:
        stats: dict = {}
        for r in self._q("SELECT status, COUNT(*) AS n, AVG(finished - started) AS avg, SUM(input_tokens) AS tin, "
                         "SUM(output_tokens) AS tout FROM runs WHERE started >= ? GROUP BY status", (since,)):
            stats[r["status"]] = {"count": r["n"], "avg_seconds": round(r["avg"] or 0, 2),
                                  "input_tokens": r["tin"] or 0, "output_tokens": r["tout"] or 0}
        return stats

    def mark_interrupted_runs(self) -> None:
        """เซิร์ฟเวอร์ปิดกลางคัน — งานที่ค้างสถานะ running ไม่มีวันจบแล้ว"""
        self._q("UPDATE runs SET status = 'cancelled', error = ?, finished = ? WHERE status = 'running'",
                (self._e("เซิร์ฟเวอร์ปิดระหว่างทำงาน"), time.time()))

    def counts(self) -> dict:
        one = lambda sql: self._q(sql)[0][0]  # noqa: E731
        return {"notes": one("SELECT COUNT(*) FROM notes"), "sessions": one("SELECT COUNT(*) FROM sessions"),
                "reminders_pending": one("SELECT COUNT(*) FROM reminders WHERE done = 0"),
                "profile": one("SELECT COUNT(*) FROM profile")}

    # ------------------------------------------------------------------ announcements
    def announce(self, kind: str, title: str, text: str) -> int:
        return self._insert("INSERT INTO announcements (kind, title, text, created) VALUES (?, ?, ?, ?)",
                            (kind, self._e(title), self._e(text), time.time()))

    def announcements(self, unread_only: bool = False, limit: int = 50) -> list[dict]:
        sql = "SELECT * FROM announcements" + (" WHERE read = 0" if unread_only else "") + " ORDER BY id DESC LIMIT ?"
        return [self._row("announcements", r) for r in self._q(sql, (limit,))]

    def mark_read(self, ids: list[int] | None = None) -> None:
        if ids is None:
            self._q("UPDATE announcements SET read = 1")
        else:
            self._q(f"UPDATE announcements SET read = 1 WHERE id IN ({','.join('?' * len(ids))})", tuple(ids))

    # ------------------------------------------------------------------ ส่งออก / ลบทั้งหมด (แท็บความเป็นส่วนตัว)
    def export(self) -> dict:
        """ข้อมูลส่วนตัวทั้งหมดแบบถอดรหัสแล้ว (JSON) — ไม่รวม thinking/native และภาพ"""
        sessions = []
        for s in self.sessions(100_000):
            msgs = [{k: v for k, v in m.items() if k not in ("native", "images")} for m in self.messages(s["id"])]
            sessions.append({**s, "messages": msgs})
        return {"exported_at": time.time(), "profile": self.profile(), "notes": self.notes(100_000),
                "reminders": self.reminders(status="all"), "announcements": self.announcements(limit=100_000),
                "sessions": sessions, "runs": self.runs(100_000)}

    def wipe(self) -> dict:
        """ลบข้อมูลส่วนตัวทุกตาราง แล้ว VACUUM (secure_delete เขียนทับหน้าที่ลบด้วยศูนย์)"""
        counts = {}
        with self._lock:
            for table in _SECRET:
                counts[table] = self._db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                self._db.execute(f"DELETE FROM {table}")
            self._db.commit()
            if self.path != ":memory:":
                self._db.execute("VACUUM")
        return counts


def open_store(path: Path | str | None = None) -> Store:
    """ที่เก็บตามค่าตั้ง: APRIL_ENCRYPT_DATA เปิด = สร้าง/ใช้กุญแจใน Keychain · ปิดแต่มีกุญแจเก่า = ถอดข้อมูลกลับ"""
    from april.config import settings
    from april.privacy import redact
    from april.privacy.keys import data_key

    encrypt = settings.encrypt
    key = data_key(create=encrypt)
    store = Store(path or settings.db_path, Cipher(key) if key else None, encrypt)
    redact.attach(store.profile)
    return store
