"""
april/config.py
-----------------
ค่าตั้งทั้งหมดของ April — อ่านจาก env (ขึ้นต้น APRIL_) และไฟล์ .env ที่รากโปรเจกต์
API key ของผู้ให้บริการใช้ชื่อมาตรฐานของแต่ละเจ้า (ANTHROPIC_API_KEY, OPENAI_API_KEY, GEMINI_API_KEY, OLLAMA_API_KEY)
"""

from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


def _auto(value: str, default: bool) -> bool:
    """ค่าตั้งแบบ auto/true/false — auto (หรือว่าง) = ตามรุ่นของแอป"""
    v = (value or "auto").strip().lower()
    return default if v == "auto" else v in ("1", "true", "yes", "on")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="APRIL_", env_file=ROOT / ".env", extra="ignore")

    # รุ่นของแอป: local = April (โมเดลในเครื่อง + cloud สำรอง) · api = AprilAPI (Claude API อย่างเดียว ไม่มี Ollama)
    edition: str = "local"

    # ตัวตน
    name: str = "April"
    owner_name: str = ""                  # ชื่อเจ้านาย (ว่าง = เรียกว่า "บอส")
    timezone: str = "Asia/Bangkok"
    language: str = "ไทย"
    particle: str = "ครับ"                # คำลงท้าย (ครับ / ค่ะ)

    # ที่เก็บข้อมูล / เซิร์ฟเวอร์
    data_dir: Path = ROOT / "data"
    host: str = "127.0.0.1"
    port: int = 8100                      # Envy ใช้ 8000 — รันคู่กันได้
    api_token: str = ""                   # ตั้งไว้ = ทุกคำขอต้องมี Authorization: Bearer <token>

    # โมเดล
    models_file: Path = Path(__file__).resolve().parent / "models.yaml"
    default_model: str = "auto"           # auto = cloud ตัวแรกที่พร้อม แล้วสำรองไปโมเดลในเครื่อง
    ollama_url: str = "http://127.0.0.1:11434"

    # agent loop
    max_steps: int = 8                    # จำนวนรอบเรียกเครื่องมือสูงสุดต่อคำขอ
    history_messages: int = 30            # ข้อความล่าสุดของ session ที่ส่งให้โมเดล
    tool_timeout_seconds: float = 30.0
    checklist_enabled: bool = False       # คิดก่อนตอบ ตรวจก่อนส่ง (agent/checklist.py)
    allow_actions: bool = True            # False = ปิดเครื่องมือที่ทำงานกับเครื่อง (เปิดแอป/เว็บ/ไฟล์/เพลง/แจ้งเตือน)
    file_roots: str = ""                  # โฟลเดอร์ที่ find_files/read_file/open_file เข้าถึงได้ (คั่นด้วย , · ว่าง = โฟลเดอร์บ้าน)

    # งานเชิงรุก
    briefing_time: str = ""               # "07:30" = สรุปประจำวันทุกเช้า (ว่าง = ปิด)
    notify_mac: bool = True               # แจ้งเตือนขึ้นจอ macOS

    # การมองเห็น (กล้องของ Mac ผ่านแอป — april/vision.py)
    vision_model: str = "local"           # โมเดลที่เฝ้าดู/สรุปเหตุการณ์เบื้องหลัง (local = ภาพไม่ออกนอกเครื่อง ไม่เสียเงิน)
    vision_cloud: bool = True             # False = ภาพกล้องไม่ส่งให้ cloud เลย (cloud ได้แค่ผลตรวจจับเป็นข้อความ)
    vision_alerts: bool = True            # แจ้ง + พูดเมื่อมีเหตุการณ์ (ขยับตอนไม่มีคน, สัตว์, ทักทายตอนกลับมา)
    vision_watch_interval: float = 8.0    # ถามโมเดลเรื่องสิ่งที่สั่งให้เฝ้าดูถี่สุดทุกกี่วินาที
    vision_alert_cooldown: float = 120.0  # เหตุการณ์ชนิดเดียวกันแจ้งซ้ำได้หลังกี่วินาที
    vision_welcome_after: float = 600.0   # หายจากหน้ากล้องนานกว่านี้แล้วกลับมา = ทักทาย + สรุปสิ่งที่พลาด

    # ข้อมูลส่วนบุคคล (april/privacy) — auto = เปิดใน AprilAPI ปิดใน April
    encrypt_data: str = "auto"            # เข้ารหัสฐานข้อมูลบนเครื่อง (กุญแจอยู่ใน Keychain ของ Mac)
    redact_cloud: str = "auto"            # ปิดบังเลขบัตร เบอร์โทร อีเมล บัญชี ก่อนส่งให้โมเดล cloud
    vision_llm: str = "auto"              # ให้ LLM ดูภาพเบื้องหลัง (เฝ้าดู/สรุปเหตุการณ์) — AprilAPI ปิด: ใช้ผลตรวจจับบนเครื่อง

    # API key (ชื่อมาตรฐาน ไม่มี prefix)
    anthropic_api_key: str = Field("", validation_alias=AliasChoices("ANTHROPIC_API_KEY", "APRIL_ANTHROPIC_API_KEY"))
    openai_api_key: str = Field("", validation_alias=AliasChoices("OPENAI_API_KEY", "APRIL_OPENAI_API_KEY"))
    gemini_api_key: str = Field("", validation_alias=AliasChoices("GEMINI_API_KEY", "APRIL_GEMINI_API_KEY"))
    ollama_api_key: str = Field("", validation_alias=AliasChoices("OLLAMA_API_KEY", "APRIL_OLLAMA_API_KEY"))

    @property
    def is_api(self) -> bool:
        return self.edition.strip().lower() == "api"

    @property
    def app_name(self) -> str:
        return "AprilAPI" if self.is_api else "April"

    @property
    def encrypt(self) -> bool:
        return _auto(self.encrypt_data, self.is_api)

    @property
    def redact(self) -> bool:
        return _auto(self.redact_cloud, self.is_api)

    @property
    def vision_llm_enabled(self) -> bool:
        return _auto(self.vision_llm, not self.is_api)

    @property
    def catalog_file(self) -> Path:
        """AprilAPI ใช้แค็ตตาล็อก Claude อย่างเดียว (เว้นแต่ตั้ง APRIL_MODELS_FILE เอง)"""
        if self.is_api and self.models_file == Path(__file__).resolve().parent / "models.yaml":
            return self.models_file.with_name("models-api.yaml")
        return self.models_file

    @property
    def db_path(self) -> Path:
        return self.data_dir / "april.db"

    def key(self, env_name: str) -> str:
        """API key ตามชื่อ env ที่ models.yaml อ้างถึง"""
        return {"ANTHROPIC_API_KEY": self.anthropic_api_key, "OPENAI_API_KEY": self.openai_api_key,
                "GEMINI_API_KEY": self.gemini_api_key, "OLLAMA_API_KEY": self.ollama_api_key}.get(env_name, "")


settings = Settings()
