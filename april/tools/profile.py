"""
april/tools/profile.py
------------------------
โปรไฟล์ส่วนตัวแบบมีหมวด (memory/store.py: profile) — save_profile · delete_profile
แต่ละช่องมีระดับการแชร์:
  share  ส่งให้โมเดลตามจริง (อยู่ใน system prompt)
  mask   โมเดล cloud เห็นเป็นรหัส <<PRIVATE_...>> แต่เครื่องมือได้ค่าจริง (privacy/redact.py)
  local  ไม่ออกจากเครื่องเลย — ไม่อยู่ใน prompt เครื่องมือนี้ก็ไม่คืนค่า (ดู/แก้ได้ในแท็บความเป็นส่วนตัวเท่านั้น)
"""

from april.memory.store import PROFILE_CATEGORIES, SHARE_LEVELS
from april.tools.registry import ToolContext, registry


@registry.tool(
    "save_profile",
    "บันทึก/แก้ข้อมูลส่วนตัวของเจ้านายเป็นช่องในโปรไฟล์ (หมวด + ชื่อช่อง + ค่า) เช่น ครอบครัว · แม่: คุณสมศรี"
    " · ที่อยู่และการติดต่อ · เบอร์แม่: 081-... · สุขภาพ · แพ้ยา: เพนิซิลลิน — ชื่อช่องเดิมในหมวดเดิม = แก้ค่าเดิม"
    " · share ไม่ต้องใส่ (ใช้ค่าตามหมวด) เว้นแต่เจ้านายบอกว่าห้ามส่งออก (local) หรือให้ปิดบัง (mask)",
    {"type": "object", "properties": {
        "category": {"type": "string", "enum": list(PROFILE_CATEGORIES)},
        "label": {"type": "string", "description": "ชื่อช่อง เช่น ชื่อเล่น วันเกิด แม่ เบอร์แม่ ที่อยู่บ้าน"},
        "value": {"type": "string"},
        "share": {"type": "string", "enum": list(SHARE_LEVELS)},
    }, "required": ["category", "label", "value"]})
async def save_profile(category: str, label: str, value: str, ctx: ToolContext, share: str | None = None) -> str:
    try:
        item_id = ctx.store.set_profile(category, label, value, share)
    except ValueError as exc:
        return f"ERROR: {exc}"
    level = next(p["share"] for p in ctx.store.profile() if p["id"] == item_id)
    note = {"share": "", "mask": " (ส่งให้โมเดล cloud เป็นรหัส)", "local": " (เก็บในเครื่องเท่านั้น)"}[level]
    return f"บันทึกในโปรไฟล์แล้ว #{item_id}: {category} · {label}{note}"


@registry.tool("delete_profile", "ลบช่องในโปรไฟล์ส่วนตัว (id จากหัวข้อโปรไฟล์ใน system prompt หรือ save_profile)",
               {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]})
async def delete_profile(id: int, ctx: ToolContext) -> str:  # noqa: A002 — ชื่อ argument ที่โมเดลเห็น
    return "ลบแล้ว" if ctx.store.delete_profile(id) else "ERROR: ไม่พบช่องนี้ในโปรไฟล์"
