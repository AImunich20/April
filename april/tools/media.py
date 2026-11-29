"""
april/tools/media.py
----------------------
เพลง: play_music (เปิดเพลง) · music_control (หยุด/ต่อ/ถัดไป/ย้อน/ระดับเสียง/กำลังเล่นอะไร) — action ทั้งคู่

play_music หาเพลงตามลำดับ: คลังเพลงในแอป Music -> ไฟล์เพลงในเครื่อง (Spotlight) -> YouTube (เล่นคลิปแรกที่เจอ)
- คำค้นส่งให้ AppleScript ผ่าน argv เสมอ (ไม่ต่อสตริงเข้าสคริปต์ จึงไม่โดน injection)
- เพลงจากคลังถูกใส่ใน playlist ชื่อ "April" แล้วเล่นต่อกันทั้งชุด (เช่นสั่งชื่อศิลปิน = เล่นทุกเพลงของศิลปินนั้น)
- ไฟล์เพลงในเครื่องเปิดด้วย QuickTime Player (เปิดด้วย Music จะ import เข้าคลังโดยไม่ได้ขอ)
- ครั้งแรกที่สั่ง Music/Spotify macOS จะถามสิทธิ์ Automation ให้กดอนุญาต
"""

import asyncio
import re
from urllib.parse import quote_plus

import httpx

from april.tools.builtin import _is_mac, _run
from april.tools.registry import registry

_MAX_QUEUE = 100

_PLAY_LIBRARY = """
on run argv
    set q to item 1 of argv
    set wantShuffle to (item 2 of argv is "1")
    tell application "Music"
        set hits to (every track of library playlist 1 whose name contains q or artist contains q or album contains q)
        set n to count of hits
        if n is 0 then return "NONE"
        if not (exists user playlist "April") then make new user playlist with properties {name:"April"}
        set pl to user playlist "April"
        delete every track of pl
        set lim to n
        if lim > %d then set lim to %d
        repeat with i from 1 to lim
            duplicate (item i of hits) to pl
        end repeat
        set shuffle enabled to wantShuffle
        play pl
        delay 0.3
        set ct to current track
        return (n as text) & tab & (name of ct) & tab & (artist of ct)
    end tell
end run
""" % (_MAX_QUEUE, _MAX_QUEUE)

_CONTROL = {
    "play": "play", "pause": "pause", "toggle": "playpause", "stop": "pause",
    "next": "next track", "previous": "previous track",
}
_NOW_PLAYING = """
tell application "%s"
    if player state is stopped then return "STOPPED"
    set t to current track
    return (player state as text) & tab & (name of t) & tab & (artist of t) & tab & (album of t)
end tell
"""


async def _app_running(name: str) -> bool:
    try:
        await _run("pgrep", "-x", name, timeout=3.0)
        return True
    except (RuntimeError, OSError, asyncio.TimeoutError):
        return False


async def player() -> str:
    """แอปเพลงที่ควรสั่ง: Spotify ถ้าเปิดอยู่ ไม่งั้น Music"""
    return "Spotify" if await _app_running("Spotify") else "Music"


async def _youtube_first(query: str) -> str | None:
    """video id ของผลแรกบน YouTube (ไม่ได้ = None แล้วเปิดหน้าค้นหาแทน)"""
    try:
        async with httpx.AsyncClient(timeout=6.0, follow_redirects=True,
                                     headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "th,en"}) as c:
            r = await c.get("https://www.youtube.com/results", params={"search_query": query})
        m = re.search(r'"videoId":"([\w-]{11})"', r.text)
        return m.group(1) if m else None
    except httpx.HTTPError:
        return None


async def _play_youtube(query: str) -> str:
    vid = await _youtube_first(query)
    if vid:
        await _run("open", f"https://www.youtube.com/watch?v={vid}")
        return f"เปิด \"{query}\" บน YouTube (คลิปแรกที่ค้นเจอ) ในเบราว์เซอร์แล้ว"
    await _run("open", f"https://www.youtube.com/results?search_query={quote_plus(query)}")
    return f"เปิดหน้าค้นหา \"{query}\" บน YouTube แล้ว (ยังไม่ได้กดเล่น — ให้เจ้านายเลือกคลิป)"


async def _play_library(query: str, shuffle: bool) -> str | None:
    try:
        out = await _run("osascript", "-e", _PLAY_LIBRARY, query, "1" if shuffle else "0", timeout=25.0)
    except (RuntimeError, asyncio.TimeoutError) as exc:
        if "-1743" in str(exc) or "not allowed" in str(exc).lower():
            raise RuntimeError("macOS ยังไม่อนุญาตให้ April สั่งแอป Music — เปิด System Settings > Privacy & Security"
                               " > Automation แล้วอนุญาต") from exc
        return None
    if out == "NONE" or "\t" not in out:
        return None
    count, name, artist = (out.split("\t") + ["", ""])[:3]
    extra = f" (เจอ {count} เพลง เล่นต่อกันใน playlist \"April\")" if count not in ("1", "") else ""
    return f"กำลังเล่น {name} — {artist} จากคลังเพลง Music{extra}"


async def _play_file(query: str) -> str | None:
    from april.tools.files import find_files
    hits = await find_files(query, kind="audio", limit=1)
    if not isinstance(hits, list) or not hits:
        return None
    await _run("open", "-a", "QuickTime Player", hits[0]["path"])
    return f"เปิดไฟล์เพลง {hits[0]['name']} ด้วย QuickTime Player แล้ว"


@registry.tool(
    "play_music",
    "เปิดเพลงตามชื่อเพลง ศิลปิน หรืออัลบั้ม: หาในคลังเพลง Music ก่อน แล้วไฟล์เพลงในเครื่อง แล้วค่อย YouTube"
    " · source บังคับแหล่งได้ (เช่นเจ้านายบอก \"จากยูทูป\") · query ว่าง = เล่นต่อจากที่หยุดไว้",
    {"type": "object", "properties": {
        "query": {"type": "string", "description": "ชื่อเพลง/ศิลปิน/อัลบั้ม/แนวเพลง เช่น \"Bodyslam\" \"เพลงฟังสบาย\""},
        "source": {"type": "string", "enum": ["auto", "library", "file", "youtube"]},
        "shuffle": {"type": "boolean", "description": "สุ่มลำดับ (เฉพาะคลังเพลง)"},
    }, "required": []}, action=True)
async def play_music(query: str = "", source: str = "auto", shuffle: bool = False) -> str:
    if not _is_mac():
        return "ERROR: ใช้ได้เฉพาะบน macOS"
    query = query.strip()
    if not query:
        return await music_control("play")
    try:
        if source in ("auto", "library"):
            done = await _play_library(query, shuffle)
            if done:
                return done
        if source in ("auto", "file"):
            done = await _play_file(query)
            if done:
                return done
    except RuntimeError as exc:
        if source != "auto":
            return f"ERROR: {exc}"
    if source in ("auto", "youtube"):
        return await _play_youtube(query)
    return f"ERROR: ไม่พบ \"{query}\" ใน{'คลังเพลง Music' if source == 'library' else 'ไฟล์เพลงในเครื่อง'}"


@registry.tool(
    "music_control",
    "คุมเพลงที่กำลังเล่นในแอป Music หรือ Spotify (ใช้ Spotify ถ้าเปิดอยู่): play pause toggle next previous stop"
    " · now_playing = กำลังเล่นเพลงอะไร · volume_up / volume_down / set_volume = ระดับเสียงของเครื่อง (0-100)",
    {"type": "object", "properties": {
        "action": {"type": "string", "enum": [*_CONTROL, "now_playing", "volume_up", "volume_down", "set_volume"]},
        "volume": {"type": "integer", "description": "ระดับเสียง 0-100 สำหรับ set_volume"},
    }, "required": ["action"]}, action=True)
async def music_control(action: str, volume: int | None = None) -> str:
    if not _is_mac():
        return "ERROR: ใช้ได้เฉพาะบน macOS"
    if action.startswith("volume") or action == "set_volume":
        current = int(await _run("osascript", "-e", "output volume of (get volume settings)", timeout=5.0) or 0)
        if action == "set_volume":
            if volume is None:
                return "ERROR: set_volume ต้องระบุ volume (0-100)"
            target = volume
        else:
            target = current + (10 if action == "volume_up" else -10)
        target = max(0, min(100, target))
        await _run("osascript", "-e", f"set volume output volume {target}", timeout=5.0)
        return f"ปรับเสียงเครื่องจาก {current} เป็น {target} แล้ว"
    app = await player()
    if not await _app_running(app) and action != "play":
        return f"ไม่มีเพลงเล่นอยู่ (แอป {app} ไม่ได้เปิด)"
    if action == "now_playing":
        out = await _run("osascript", "-e", _NOW_PLAYING % app, timeout=8.0)
        if out == "STOPPED":
            return f"{app} ไม่ได้เล่นเพลงอยู่"
        state, name, artist, album = (out.split("\t") + ["", "", ""])[:4]
        return f"{app} {'กำลังเล่น' if 'play' in state else 'หยุดไว้ที่'} {name} — {artist}" + (f" (อัลบั้ม {album})"
                                                                                            if album else "")
    await _run("osascript", "-e", f'tell application "{app}" to {_CONTROL[action]}', timeout=8.0)
    words = {"play": "เล่นต่อ", "pause": "หยุดเพลง", "toggle": "สลับเล่น/หยุด", "stop": "หยุดเพลง",
             "next": "ข้ามไปเพลงถัดไป", "previous": "ย้อนกลับเพลงก่อน"}
    return f"{words[action]}ใน {app} แล้ว"
