"""
april/tools/files.py
----------------------
ไฟล์ของเจ้านาย: find_files (หา) · read_file (อ่าน) · open_file (เปิด — action)

ขอบเขตความปลอดภัย
- เข้าถึงได้เฉพาะใต้โฟลเดอร์ที่อนุญาต (APRIL_FILE_ROOTS คั่นด้วย , — ว่าง = โฟลเดอร์บ้าน) หลัง resolve symlink แล้ว
- ไฟล์ลับไม่ถูกค้นเจอ อ่าน หรือเปิดเลย: กุญแจ SSH/GPG, .env, คีย์/ใบรับรอง, Keychain, โฟลเดอร์ credential ของ cloud CLI
  (เนื้อหาไฟล์ที่อ่านถูกส่งให้โมเดล ซึ่งอาจเป็น cloud)
- open_file ไม่เปิดไฟล์ที่รันได้ (.app .command .sh .pkg ...) — `open` จะรันมันทันที · แอปใช้ open_app
- เนื้อหาไฟล์เป็นข้อมูล ไม่ใช่คำสั่ง (กติกาเดียวกับหน้าเว็บ — agent/prompts.py)
"""

import asyncio
import base64
import fnmatch
import os
import tempfile
import time
from pathlib import Path

from april.config import settings
from april.tools.builtin import _is_mac, _run
from april.tools.registry import ToolOutput, registry

# โฟลเดอร์/ไฟล์ลับ — ตรงชื่อส่วนใดส่วนหนึ่งของ path (ไม่สนตัวพิมพ์)
_SECRET_DIRS = {".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker", ".password-store", ".gcloud", "keychains",
                ".config/gcloud"}
_SECRET_FILES = [".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "*.keychain", "*.keychain-db", "id_rsa*",
                 "id_ed25519*", "id_ecdsa*", "id_dsa*", ".netrc", ".npmrc", ".pypirc", ".git-credentials",
                 "credentials", "credentials.json", "*.kdbx", "*secret*"]
# `open` รันไฟล์พวกนี้ทันที (หรือเปิดตัวติดตั้ง) — ไม่ใช่ "เปิดไฟล์" ในความหมายของเจ้านาย
_EXECUTABLE = {".app", ".command", ".sh", ".zsh", ".bash", ".tool", ".pkg", ".mpkg", ".dmg", ".terminal", ".workflow",
               ".scpt", ".scptd", ".applescript", ".action", ".prefpane", ".jar", ".py", ".rb", ".pl", ".bin", ".exe",
               ".webloc", ".inetloc", ".fileloc", ".shortcut", ".mobileconfig"}

KINDS = {
    "document": {".pdf", ".doc", ".docx", ".pages", ".rtf", ".txt", ".md", ".odt", ".key", ".ppt", ".pptx", ".numbers",
                 ".xls", ".xlsx", ".csv"},
    "pdf": {".pdf"},
    "image": {".jpg", ".jpeg", ".png", ".heic", ".gif", ".webp", ".tiff", ".bmp", ".svg"},
    "audio": {".mp3", ".m4a", ".aac", ".wav", ".flac", ".aiff", ".ogg", ".alac"},
    "video": {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm"},
    "spreadsheet": {".xls", ".xlsx", ".numbers", ".csv", ".tsv"},
    "code": {".py", ".js", ".ts", ".swift", ".java", ".c", ".cpp", ".h", ".go", ".rs", ".rb", ".php", ".html", ".css",
             ".json", ".yaml", ".yml", ".toml", ".sh", ".sql"},
    "folder": set(),
}
_TEXT_EXT = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".log",
             ".xml", ".srt", ".vtt"} | KINDS["code"]
_RICH_EXT = {".doc", ".docx", ".rtf", ".rtfd", ".odt", ".html", ".htm", ".webarchive", ".wordml"}   # macOS textutil
_IMAGE_EXT = KINDS["image"] - {".svg"}
_MAX_TEXT_BYTES = 20_000_000


def roots() -> list[Path]:
    raw = [p.strip() for p in settings.file_roots.split(",") if p.strip()]
    return [Path(p).expanduser().resolve() for p in raw] or [Path.home().resolve()]


def _under(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def is_secret(path: Path) -> bool:
    parts = [p.lower() for p in path.parts]
    joined = "/".join(parts)
    if any(d in parts or f"/{d}/" in f"/{joined}/" for d in _SECRET_DIRS):
        return True
    name = path.name.lower()
    if name.endswith(".key") and _is_keynote(path):
        return False
    return any(fnmatch.fnmatch(name, pat) for pat in _SECRET_FILES)


def _is_keynote(path: Path) -> bool:
    """.key ใช้ทั้งคีย์ลับ (ข้อความ PEM) และไฟล์ Keynote (zip หรือ package) — Keynote ไม่ใช่ความลับ"""
    try:
        if path.is_dir():
            return True
        with path.open("rb") as f:
            return f.read(2) == b"PK"
    except OSError:
        return False


def _hidden(path: Path, root: Path) -> bool:
    """ซ่อนจากผลค้นหา: ไฟล์/โฟลเดอร์จุด และ ~/Library (ยกเว้น iCloud Drive ที่อยู่ใน Library/Mobile Documents)"""
    rel = path.relative_to(root).parts if _under(path, root) else path.parts
    if any(p.startswith(".") for p in rel):
        return True
    return len(rel) > 0 and rel[0] == "Library" and not (len(rel) > 1 and rel[1] == "Mobile Documents")


def resolve(raw: str) -> Path:
    """path จากโมเดล -> path จริงที่อนุญาต (ไม่ผ่าน = ValueError พร้อมเหตุผลที่โมเดลอ่านแล้วแก้ได้)"""
    raw = (raw or "").strip().strip("'\"")
    if not raw:
        raise ValueError("ไม่ได้ระบุ path")
    if raw == "~" or raw.startswith("~/"):
        raw = str(Path.home()) + raw[1:]
    path = Path(raw)
    if not path.is_absolute():
        path = Path.home() / path
    path = path.resolve()
    allowed = roots()
    if not any(_under(path, r) for r in allowed):
        raise ValueError(f"เข้าถึงได้เฉพาะไฟล์ใน {', '.join(str(r) for r in allowed)}")
    if is_secret(path):
        raise ValueError("ไฟล์นี้เป็นข้อมูลลับ (กุญแจ/รหัสผ่าน/คีย์) April ไม่อ่านและไม่เปิด")
    if not path.exists():
        raise ValueError(f"ไม่พบไฟล์ {path} — ใช้ find_files หา path ที่ถูกก่อน")
    return path


def _size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return ""


def _describe(path: Path) -> dict:
    st = path.stat()
    home = str(Path.home())
    shown = str(path)
    return {"path": shown, "short": "~" + shown[len(home):] if shown.startswith(home) else shown,
            "name": path.name, "folder": path.is_dir(), "size": None if path.is_dir() else _size(st.st_size),
            "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime))}


def _matches_kind(path: Path, kind: str) -> bool:
    if not kind:
        return True
    if kind == "folder":
        return path.is_dir() and path.suffix.lower() not in _EXECUTABLE
    return path.suffix.lower() in KINDS.get(kind, set())


def spotlight_query(query: str, kind: str, in_content: bool) -> str:
    """คำค้น -> ภาษา query ของ Spotlight · ชนิดไฟล์กรองใน Spotlight เลย (คำสั้นๆ อย่าง "a" เจอเป็นแสนไฟล์)"""
    q = "".join(ch for ch in query if ch not in '"\\*')
    name = f'kMDItemFSName == "*{q}*"cd'
    where = f'({name} || kMDItemTextContent == "*{q}*"cd)' if in_content else name
    if kind == "folder":
        where += ' && kMDItemContentType == "public.folder"'
    elif kind in KINDS:
        exts = " || ".join(f'kMDItemFSName == "*{e}"c' for e in sorted(KINDS[kind]))
        where += f" && ({exts})"
    return where


async def _spotlight(query: str, root: Path, kind: str, in_content: bool, max_lines: int = 3000) -> list[str]:
    """อ่านผลแบบ stream แล้วหยุดเมื่อพอ — ไม่รอ mdfind พิมพ์ครบทุกบรรทัด"""
    try:
        proc = await asyncio.create_subprocess_exec(
            "mdfind", "-onlyin", str(root), spotlight_query(query, kind, in_content),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    except OSError:
        return []
    lines: list[str] = []
    try:
        async with asyncio.timeout(8.0):
            while len(lines) < max_lines and (line := await proc.stdout.readline()):
                lines.append(line.decode(errors="replace").rstrip("\n"))
    except TimeoutError:
        pass
    finally:
        if proc.returncode is None:
            proc.kill()
        await proc.wait()
    return [line for line in lines if line]


def _walk(query: str, root: Path, budget: float = 4.0, max_entries: int = 60_000) -> list[str]:
    """สำรองเมื่อไม่มี Spotlight (ไม่ใช่ Mac / ปิด index): ค้นชื่อไฟล์ จำกัดเวลาและจำนวน"""
    q = query.lower()
    found, seen, deadline = [], 0, time.monotonic() + budget
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in ("Library", "node_modules")]
        for name in dirnames + filenames:
            seen += 1
            if q in name.lower():
                found.append(os.path.join(dirpath, name))
        if seen > max_entries or time.monotonic() > deadline:
            break
    return found


@registry.tool(
    "find_files",
    "หาไฟล์/โฟลเดอร์ในเครื่องของเจ้านายจากชื่อ (หรือจากเนื้อหาในไฟล์ด้วย in_content=true) เรียงจากแก้ไขล่าสุด"
    " ได้ path ไปใช้กับ read_file / open_file · query ใช้คำสำคัญสั้นๆ เช่น \"ภาษี 2568\" \"resume\"",
    {"type": "object", "properties": {
        "query": {"type": "string", "description": "คำในชื่อไฟล์ (หรือในเนื้อหาถ้า in_content)"},
        "kind": {"type": "string", "enum": list(KINDS), "description": "ชนิดไฟล์ที่ต้องการ (ไม่ใส่ = ทุกชนิด)"},
        "folder": {"type": "string", "description": "ค้นเฉพาะในโฟลเดอร์นี้ เช่น ~/Downloads (ไม่ใส่ = ทั้งหมด)"},
        "in_content": {"type": "boolean", "description": "ค้นจากข้อความในไฟล์ด้วย (Spotlight)"},
        "limit": {"type": "integer", "description": "จำนวนผลสูงสุด (ค่าเริ่มต้น 10)"},
    }, "required": ["query"]})
async def find_files(query: str, kind: str = "", folder: str = "", in_content: bool = False,
                     limit: int = 10) -> list[dict] | str:
    query = query.strip()
    if not query:
        return "ERROR: ไม่ได้ระบุคำค้น"
    try:
        bases = [resolve(folder)] if folder else roots()
    except ValueError as exc:
        return f"ERROR: {exc}"
    limit = max(1, min(limit, 50))
    hits: list[Path] = []
    for base in bases:
        raw = await _spotlight(query, base, kind, in_content) if _is_mac() else []
        if not raw and not in_content:
            raw = await asyncio.to_thread(_walk, query, base)
        for line in raw:
            p = Path(line)
            if _hidden(p, base) or is_secret(p) or not _matches_kind(p, kind):
                continue
            # ไฟล์ข้างในแพ็กเกจ (.app/.photoslibrary/...) ไม่ใช่สิ่งที่เจ้านายหมายถึง
            if any(part.endswith((".app", ".photoslibrary", ".musiclibrary", ".bundle", ".framework"))
                   for part in p.parts[:-1]):
                continue
            hits.append(p)
    results = []
    for p in hits:
        try:
            results.append((p.stat().st_mtime, p))
        except OSError:
            continue
    results.sort(key=lambda x: x[0], reverse=True)
    out = [_describe(p) for _, p in results[:limit]]
    if not out:
        where = folder or "เครื่อง"
        tip = "" if in_content else " (ลอง in_content=true เพื่อค้นจากเนื้อหา หรือใช้คำที่สั้นลง)"
        return f"ไม่พบไฟล์ที่ตรงกับ \"{query}\" ใน{where}{tip}"
    return out


def _read_text(path: Path) -> str:
    data = path.read_bytes()[:_MAX_TEXT_BYTES]
    for enc in ("utf-8-sig", "utf-16", "cp874", "latin-1"):
        try:
            text = data.decode(enc)
            if enc == "utf-16" and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
                continue
            return text
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _read_pdf(path: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise RuntimeError("อ่าน PDF ต้องติดตั้ง pypdf (pip install pypdf)") from exc
    reader = PdfReader(str(path))
    if reader.is_encrypted:
        try:
            reader.decrypt("")
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError("PDF นี้ใส่รหัสผ่านไว้") from exc
    pages = []
    for i, page in enumerate(reader.pages, 1):
        pages.append(f"--- หน้า {i} ---\n{(page.extract_text() or '').strip()}")
    text = "\n\n".join(pages)
    if not text.replace("--- หน้า", "").strip("-0123456789 \n"):
        raise RuntimeError("PDF นี้เป็นภาพสแกน ไม่มีข้อความให้อ่าน (เปิดด้วย open_file ให้เจ้านายดูแทน)")
    return text


async def _read_image(path: Path) -> ToolOutput:
    """ย่อเป็น JPEG ด้านยาว 1280 (sips ของ macOS — รองรับ HEIC) แล้วแนบให้โมเดลดู"""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "img.jpg"
        await _run("sips", "-s", "format", "jpeg", "-s", "formatOptions", "80", "-Z", "1280", str(path),
                   "--out", str(out), timeout=20.0)
        data = base64.b64encode(out.read_bytes()).decode()
    return ToolOutput(f"ภาพจากไฟล์ {path.name} ({_size(path.stat().st_size)}) แนบมาให้ดูแล้ว", [data])


@registry.tool(
    "read_file",
    "อ่านเนื้อหาไฟล์ในเครื่อง: ข้อความ/โค้ด/CSV, PDF, Word/RTF/HTML, รูปภาพ (ได้ภาพไปดู) หรือรายการในโฟลเดอร์"
    " · ไฟล์ยาวอ่านต่อด้วย offset · ไม่รู้ path ให้ find_files ก่อน",
    {"type": "object", "properties": {
        "path": {"type": "string", "description": "path เต็ม หรือเริ่มด้วย ~/"},
        "offset": {"type": "integer", "description": "เริ่มอ่านที่ตัวอักษรที่เท่าไร (สำหรับอ่านต่อ)"},
        "max_chars": {"type": "integer", "description": "อ่านสูงสุดกี่ตัวอักษร (ค่าเริ่มต้น 12000)"},
    }, "required": ["path"]})
async def read_file(path: str, offset: int = 0, max_chars: int = 12_000) -> str | ToolOutput:
    try:
        p = resolve(path)
    except ValueError as exc:
        return f"ERROR: {exc}"
    if p.is_dir() and p.suffix.lower() not in (".rtfd", ".pages", ".numbers", ".key"):
        entries = []
        for child in sorted(p.iterdir(), key=lambda c: c.name.lower()):
            if child.name.startswith(".") or is_secret(child):
                continue
            entries.append(child.name + ("/" if child.is_dir() else ""))
        head = f"โฟลเดอร์ {p} มี {len(entries)} รายการ"
        return head + ":\n" + "\n".join(entries[:300]) + ("\n…" if len(entries) > 300 else "")
    ext = p.suffix.lower()
    try:
        if ext in _IMAGE_EXT:
            if not _is_mac():
                return "ERROR: อ่านรูปภาพได้เฉพาะบน macOS"
            return await _read_image(p)
        if ext == ".pdf":
            try:
                text = await asyncio.to_thread(_read_pdf, p)
            except RuntimeError as exc:
                if "สแกน" not in str(exc):
                    raise
                text = ""
            pages = text.count("--- หน้า ")
            if _is_mac() and len(text) - pages * 12 < 80 * max(pages, 1):
                # ข้อความน้อยผิดปกติ = น่าจะเป็นภาพสแกน -> แนบหน้าแรกเป็นภาพ (sips อ่าน PDF หน้า 1 ได้)
                shot = await _read_image(p)
                note = (f"[{p.name}: PDF นี้น่าจะเป็นภาพสแกน ข้อความที่ดึงได้น้อยหรือเพี้ยน — แนบภาพหน้า 1 มาให้อ่านแทน]\n"
                        f"{text[:2000]}")
                return ToolOutput(note, shot.images)
        elif ext in _RICH_EXT and _is_mac():
            text = await _run("textutil", "-convert", "txt", "-stdout", str(p), timeout=20.0)
        elif ext in (".pages", ".numbers", ".key", ".xlsx", ".xls", ".pptx", ".ppt"):
            return (f"ERROR: ยังอ่านไฟล์ {ext} โดยตรงไม่ได้ — เปิดให้เจ้านายดูด้วย open_file"
                    " หรือให้ส่งออกเป็น PDF/CSV ก่อน")
        elif ext in _TEXT_EXT or p.stat().st_size < 2_000_000:
            text = await asyncio.to_thread(_read_text, p)
            if "\x00" in text[:4000]:
                return f"ERROR: {p.name} เป็นไฟล์ binary อ่านเป็นข้อความไม่ได้ (เปิดด้วย open_file แทน)"
        else:
            return f"ERROR: {p.name} ใหญ่ {_size(p.stat().st_size)} และไม่ใช่ไฟล์ข้อความ"
    except RuntimeError as exc:
        return f"ERROR: {exc}"
    offset = max(0, offset)
    max_chars = max(500, min(max_chars, 40_000))
    chunk = text[offset:offset + max_chars]
    total = len(text)
    header = f"[{p} · {_size(p.stat().st_size)} · ตัวอักษร {offset:,}-{offset + len(chunk):,} จาก {total:,}]"
    tail = (f"\n[ยังมีต่อ — อ่านต่อด้วย offset={offset + len(chunk)}]" if offset + len(chunk) < total else "")
    return f"{header}\n{chunk}{tail}"


@registry.tool(
    "open_file",
    "เปิดไฟล์หรือโฟลเดอร์ในเครื่องด้วยแอปที่เหมาะสม (PDF รูป วิดีโอ เอกสาร โฟลเดอร์ใน Finder)"
    " · reveal=true = แค่ชี้ให้ดูใน Finder · app = บังคับเปิดด้วยแอปนี้ · ไม่รู้ path ให้ find_files ก่อน",
    {"type": "object", "properties": {
        "path": {"type": "string"},
        "reveal": {"type": "boolean", "description": "แสดงไฟล์ใน Finder แทนการเปิด"},
        "app": {"type": "string", "description": "ชื่อแอปที่จะใช้เปิด เช่น Preview, QuickTime Player (ไม่บังคับ)"},
    }, "required": ["path"]}, action=True)
async def open_file(path: str, reveal: bool = False, app: str = "") -> str:
    if not _is_mac():
        return "ERROR: ใช้ได้เฉพาะบน macOS"
    try:
        p = resolve(path)
    except ValueError as exc:
        return f"ERROR: {exc}"
    if not reveal and p.suffix.lower() in _EXECUTABLE:
        return (f"ERROR: {p.name} เป็นไฟล์ที่รันได้ April ไม่เปิดให้เพื่อความปลอดภัย"
                " (แอปใช้ open_app · หรือใช้ reveal=true เพื่อชี้ใน Finder)")
    if reveal:
        await _run("open", "-R", str(p))
        return f"ชี้ {p.name} ใน Finder แล้ว"
    if app:
        from april.tools.builtin import _APP_NAME
        if not _APP_NAME.match(app) or app.startswith("-"):
            return "ERROR: ชื่อแอปไม่ถูกต้อง"
        await _run("open", "-a", app, str(p))
        return f"เปิด {p.name} ด้วย {app} แล้ว"
    await _run("open", str(p))
    return f"เปิด{'โฟลเดอร์' if p.is_dir() else ''} {p.name} แล้ว"
