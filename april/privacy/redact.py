"""
april/privacy/redact.py
-------------------------
ปิดบังข้อมูลส่วนบุคคลก่อนส่งให้โมเดล cloud แล้วแปลงกลับบนเครื่อง

  ออก:  "โทรหาแม่ 081-234-5678"      -> Claude เห็น "โทรหาแม่ <<PHONE_3fa29c>>"
  กลับ: คำตอบ / token ที่ stream / argument ของเครื่องมือ ที่มี <<PHONE_3fa29c>> -> "081-234-5678"
        (เครื่องมือได้ค่าจริงเสมอ · ผู้ใช้เห็นค่าจริงเสมอ · ฐานข้อมูลเก็บค่าจริง (เข้ารหัส) — มีแค่ cloud ที่ไม่เห็น)

รหัส = HMAC ของค่า (กุญแจลับบนเครื่อง — privacy/keys.py) -> ค่าเดิมได้รหัสเดิมทุกครั้งทุกบทสนทนา
ข้อความเก่าในประวัติจึงถูกแทนเหมือนเดิม และ thinking block ของ Claude ที่ส่งกลับแบบไม่แก้ไข (native) ยังตรงกัน

ที่ตรวจจับ: เลขบัตรประชาชนไทย (ตรวจ checksum) · เบอร์โทรไทย · อีเมล · บัตรเครดิต (ตรวจ Luhn) · เลขบัญชีธนาคารแบบมีขีด
            + ค่าในโปรไฟล์ที่ตั้งเป็น "ปิดบัง" (ที่อยู่ ชื่อจริง ฯลฯ — regex จับที่อยู่ไม่ได้ จึงให้เจ้านายเลือกเอง)
ไม่ครอบคลุมข้อความในภาพ (ภาพกล้อง/ไฟล์รูปส่งไปทั้งภาพ)
"""

import hashlib
import hmac
import re
from typing import Callable

_TOKEN = re.compile(r"<<([A-Z]+)_([0-9a-f]{6})>>")
_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_THAI_ID = re.compile(r"(?<!\d)\d[- ]?\d{4}[- ]?\d{5}[- ]?\d{2}[- ]?\d(?!\d)")
_CARD = re.compile(r"(?<!\d)(?:\d[- ]?){12,18}\d(?!\d)")
_BANK = re.compile(r"(?<!\d)\d{3}-\d-\d{5}-\d(?!\d)")
_PHONE = re.compile(r"(?<![\d+])(?:\+66[- ]?|0)(?:[689]\d|2)[- ]?\d{3}[- ]?\d{3,4}(?!\d)")

_profile_source: Callable[[], list[dict]] = lambda: []   # noqa: E731 — memory/store.py ตั้งให้ (attach)


def attach(source: Callable[[], list[dict]]) -> None:
    """ให้ redactor รู้ค่าในโปรไฟล์ที่ต้องปิดบัง (share == "mask")"""
    global _profile_source
    _profile_source = source


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


def thai_id_ok(s: str) -> bool:
    d = [int(c) for c in _digits(s)]
    if len(d) != 13:
        return False
    return (11 - sum(d[i] * (13 - i) for i in range(12)) % 11) % 10 == d[12]


def luhn_ok(s: str) -> bool:
    d = [int(c) for c in _digits(s)][::-1]
    if not 13 <= len(d) <= 19:
        return False
    total = sum(x if i % 2 == 0 else (x * 2 - 9 if x * 2 > 9 else x * 2) for i, x in enumerate(d))
    return total % 10 == 0


def _phone(s: str) -> str:
    """เบอร์รูปแบบเดียวกัน: +66 81 234 5678 = 0812345678"""
    d = _digits(s)
    return "0" + d[2:] if d.startswith("66") else d


# (ชนิด, pattern, ตัวตรวจเพิ่ม, ค่าที่ใช้คิดรหัส) — ลำดับสำคัญ: ตัวที่เจาะจงกว่าก่อน
_RULES = [
    ("EMAIL", _EMAIL, None, str.lower),
    ("IDCARD", _THAI_ID, thai_id_ok, _digits),
    ("CARD", _CARD, luhn_ok, _digits),
    ("BANK", _BANK, None, _digits),
    ("PHONE", _PHONE, lambda s: len(_phone(s)) in (9, 10), _phone),
]


class Redactor:
    def __init__(self, secret: bytes, masked: list[str] | None = None, patterns: bool = True):
        """patterns = ตรวจจับเลขบัตร/เบอร์/อีเมล/บัญชี/บัตรเครดิตด้วย (APRIL_REDACT_CLOUD)
        ค่าโปรไฟล์ที่ตั้งเป็น "ปิดบัง" ถูกปิดเสมอแม้ปิด patterns — เจ้านายเลือกไว้เองทีละช่อง"""
        self._secret = secret
        self._patterns = patterns
        # ค่าโปรไฟล์ที่ต้องปิดบัง — ยาวก่อน (ที่อยู่เต็มก่อนชื่อถนน) · สั้นกว่า 3 ตัวอักษรไม่ปิด (จะไปทับคำทั่วไป)
        self._masked = sorted({m.strip() for m in masked or [] if len(m.strip()) >= 3}, key=len, reverse=True)
        self.found: dict[str, str] = {}            # รหัส -> ค่าจริง (ตัวแรกที่เจอ)

    @classmethod
    def for_cloud(cls) -> "Redactor | None":
        """redactor สำหรับคำขอที่ไป cloud — None = ไม่มีอะไรต้องปิด (ปิด patterns และไม่มีช่องปิดบัง)"""
        from april.config import settings
        from april.privacy.keys import placeholder_secret
        masked = _masked_values()
        if not settings.redact and not masked:
            return None
        return cls(placeholder_secret(), masked, patterns=settings.redact)

    def _code(self, kind: str, basis: str) -> str:
        return hmac.new(self._secret, f"{kind}:{basis}".encode(), hashlib.sha256).hexdigest()[:6]

    def _token(self, kind: str, original: str, basis: str) -> str:
        tok = f"<<{kind}_{self._code(kind, basis)}>>"
        self.found.setdefault(tok, original)
        return tok

    # ------------------------------------------------------------------ ขาออก
    def text(self, s: str) -> str:
        if not s:
            return s
        for value in self._masked:
            if value.lower() in s.lower():
                s = re.sub(re.escape(value), lambda m: self._token("PRIVATE", m.group(0), value.lower()), s,
                           flags=re.I)
        for kind, pattern, check, basis in _RULES if self._patterns else ():
            def sub(m, kind=kind, check=check, basis=basis):
                raw = m.group(0)
                if check and not check(raw):
                    return raw
                return self._token(kind, raw, basis(raw))
            s = pattern.sub(sub, s)
        return s

    def obj(self, o):
        if isinstance(o, str):
            return self.text(o)
        if isinstance(o, list):
            return [self.obj(v) for v in o]
        if isinstance(o, dict):
            return {k: self.obj(v) for k, v in o.items()}
        return o

    def messages(self, msgs: list[dict]) -> list[dict]:
        """ข้อความชุดใหม่ที่ปิดบังแล้ว (ไม่แก้ของเดิม) — native ไม่แตะ: ส่งกลับ Claude แบบเดิมตามกติกา thinking
        และมีแต่รหัสอยู่แล้ว เพราะมาจากคำตอบที่ Claude สร้างจากข้อความที่ปิดบังไว้"""
        out = []
        for m in msgs:
            m = dict(m)
            for key in ("content", "text"):
                if isinstance(m.get(key), str):
                    m[key] = self.text(m[key])
            if m.get("tool_calls"):
                m["tool_calls"] = [{**c, "arguments": self.obj(c.get("arguments") or {})} for c in m["tool_calls"]]
            out.append(m)
        return out

    # ------------------------------------------------------------------ ขากลับ
    def restore(self, s: str) -> str:
        if not s or "<<" not in s:
            return s
        return _TOKEN.sub(lambda m: self.found.get(m.group(0), m.group(0)), s)

    def restore_obj(self, o):
        if isinstance(o, str):
            return self.restore(o)
        if isinstance(o, list):
            return [self.restore_obj(v) for v in o]
        if isinstance(o, dict):
            return {k: self.restore_obj(v) for k, v in o.items()}
        return o

    def stream(self, sink: Callable[[str, str], None]) -> Callable[[str, str], None]:
        """ห่อ on_event: แปลงรหัสกลับก่อนถึงผู้ใช้ — รหัสที่ถูกตัดกลาง token ถูกพักไว้จนครบ (finish ปล่อยที่เหลือ)"""
        held: dict[str, str] = {}

        def feed(kind: str, text: str) -> None:
            buf = self.restore(held.pop(kind, "") + text)
            cut = buf.rfind("<<")
            if cut == -1 or ">>" in buf[cut:] or len(buf) - cut > 20:     # รหัสยาวสุด <<PRIVATE_abcdef>> = 18
                cut = len(buf) - 1 if buf.endswith("<") else -1          # "<" ตัวเดียวท้าย chunk อาจเป็นต้นรหัส
            if cut != -1:
                buf, held[kind] = buf[:cut], buf[cut:]
            if buf:
                sink(kind, buf)

        def flush() -> None:
            for kind in list(held):
                rest = self.restore(held.pop(kind))
                if rest:
                    sink(kind, rest)

        feed.flush = flush  # type: ignore[attr-defined]
        self._flush = flush
        return feed

    def finish(self, res) -> None:
        """หลังโมเดลตอบ: ปล่อย token ที่พักไว้ + แปลงรหัสในคำตอบและ argument เครื่องมือกลับเป็นค่าจริง"""
        if getattr(self, "_flush", None):
            self._flush()
        res.text = self.restore(res.text)
        for call in res.tool_calls:
            call.arguments = self.restore_obj(call.arguments)
        if res.error:
            res.error = self.restore(res.error)


def _masked_values() -> list[str]:
    try:
        return sorted({p["value"].strip() for p in _profile_source()
                       if p.get("share") == "mask" and len((p.get("value") or "").strip()) >= 3}, key=len, reverse=True)
    except Exception:  # noqa: BLE001
        return []


def scrub(value, _masked: list[str] | None = None, patterns: bool = True):
    """ลบข้อมูลส่วนบุคคลออกจาก log (ไม่ต้องแปลงกลับ — แทนด้วยชนิดอย่างเดียว)"""
    masked = _masked_values() if _masked is None else _masked
    if isinstance(value, str):
        if not value:
            return value
        for m in masked:
            value = re.sub(re.escape(m), "<<PRIVATE>>", value, flags=re.I)
        for kind, pattern, check, _ in _RULES if patterns else ():
            value = pattern.sub(lambda m, k=kind, c=check: m.group(0) if c and not c(m.group(0)) else f"<<{k}>>",
                                value)
        return value
    if isinstance(value, list):
        return [scrub(v, masked, patterns) for v in value]
    if isinstance(value, dict):
        return {k: scrub(v, masked, patterns) for k, v in value.items()}
    return value
