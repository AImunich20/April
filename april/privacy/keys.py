"""
april/privacy/keys.py
-----------------------
กุญแจเข้ารหัสข้อมูล (32 ไบต์) — หาตามลำดับ:
  1) APRIL_DATA_KEY (hex 64 ตัว) — สำหรับเทส/เครื่องที่ไม่ใช่ Mac
  2) Keychain ของ Mac: service "<ชื่อแอป>.data-key" (April กับ AprilAPI แยกกุญแจกัน)
     สร้างผ่าน `security -i` แบบส่งคำสั่งทาง stdin — กุญแจไม่โผล่ใน argv ที่ผู้ใช้อื่นเห็นได้จาก ps
  3) ไม่ใช่ Mac: ไฟล์ data/.data-key (สิทธิ์ 600)
กุญแจหาย = อ่านข้อมูลเก่าไม่ได้ (ตั้งใจ) — สำรองด้วยปุ่ม "ส่งออกข้อมูล" ในแท็บความเป็นส่วนตัว
"""

import hashlib
import os
import platform
import secrets
import subprocess

from april.config import settings

_ACCOUNT = "data-key"
_cache: dict[str, bytes | None] = {}


def service() -> str:
    return f"{settings.app_name}.data-key"


def _from_env() -> bytes | None:
    raw = os.environ.get("APRIL_DATA_KEY", "").strip()
    if not raw:
        return None
    key = bytes.fromhex(raw)
    if len(key) != 32:
        raise ValueError("APRIL_DATA_KEY ต้องเป็น hex 64 ตัว (32 ไบต์)")
    return key


def _keychain_find() -> bytes | None:
    try:
        out = subprocess.run(["security", "find-generic-password", "-s", service(), "-a", _ACCOUNT, "-w"],
                             capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    try:
        key = bytes.fromhex(out.stdout.strip())
    except ValueError:
        return None
    return key if len(key) == 32 else None


def _keychain_create() -> bytes:
    key = secrets.token_bytes(32)
    cmd = f'add-generic-password -U -s "{service()}" -a "{_ACCOUNT}" -l "{settings.app_name} data key" -w {key.hex()}\n'
    subprocess.run(["security", "-i"], input=cmd, capture_output=True, text=True, timeout=10, check=False)
    if _keychain_find() != key:
        raise RuntimeError("บันทึกกุญแจลง Keychain ไม่สำเร็จ")
    return key


def _file_key(create: bool) -> bytes | None:
    path = settings.data_dir / ".data-key"
    if path.exists():
        return bytes.fromhex(path.read_text().strip())
    if not create:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_bytes(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(key.hex())
    return key


def data_key(create: bool = False) -> bytes | None:
    """กุญแจข้อมูล — create=True สร้างใหม่ถ้ายังไม่มี (None = ไม่มีกุญแจ)"""
    if not create and service() in _cache:
        return _cache[service()]
    key = _from_env()
    if key is None:
        if platform.system() == "Darwin":
            key = _keychain_find() or (_keychain_create() if create else None)
        else:
            key = _file_key(create)
    _cache[service()] = key
    return key


def where() -> str:
    if os.environ.get("APRIL_DATA_KEY"):
        return "APRIL_DATA_KEY"
    return f"Keychain: {service()}" if platform.system() == "Darwin" else str(settings.data_dir / ".data-key")


def placeholder_secret() -> bytes:
    """กุญแจของรหัสแทนข้อมูล (redact) — ผูกกับกุญแจข้อมูล ถ้าไม่มีใช้ salt สุ่มของเครื่องนี้
    (ไม่มีกุญแจ = cloud เดาเลขจริงจากรหัสไม่ได้ เช่นไล่เบอร์โทรทุกเบอร์แล้วเทียบ hash)"""
    key = data_key()
    if key:
        return hashlib.sha256(b"april-redact" + key).digest()
    path = settings.data_dir / ".redact-salt"
    try:
        return bytes.fromhex(path.read_text().strip())
    except (OSError, ValueError):
        salt = secrets.token_bytes(32)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(salt.hex())
        return salt
