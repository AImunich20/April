from pathlib import Path

import pytest

from april.config import settings
from april.tools import builtin, files, media
from april.tools.registry import ToolContext, registry


@pytest.fixture
def home(tmp_path, monkeypatch):
    """โฟลเดอร์บ้านปลอม — ไม่แตะไฟล์จริง และไม่เรียก Spotlight (บังคับใช้ os.walk)"""
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(settings, "file_roots", "")
    monkeypatch.setattr(files, "_is_mac", lambda: False)
    (tmp_path / "Documents").mkdir()
    (tmp_path / "Documents" / "ภาษี 2568.txt").write_text("รายได้ทั้งปี 450,000 บาท", encoding="utf-8")
    (tmp_path / "Documents" / "notes.md").write_text("x" * 30_000)
    (tmp_path / ".ssh").mkdir()
    (tmp_path / ".ssh" / "id_rsa").write_text("PRIVATE")
    (tmp_path / "project").mkdir()
    (tmp_path / "project" / ".env").write_text("ANTHROPIC_API_KEY=sk-secret")
    (tmp_path / "server.key").write_text("-----BEGIN PRIVATE KEY-----")
    (tmp_path / "deck.key").write_bytes(b"PK\x03\x04keynote")
    (tmp_path / "run.command").write_text("rm -rf ~")
    return tmp_path


async def test_find_files_by_name_skips_secrets(home):
    hits = await files.find_files("ภาษี")
    assert [h["name"] for h in hits] == ["ภาษี 2568.txt"] and hits[0]["short"].startswith("~/Documents")
    assert await files.find_files("id_rsa") == "ไม่พบไฟล์ที่ตรงกับ \"id_rsa\" ในเครื่อง (ลอง in_content=true เพื่อค้นจากเนื้อหา หรือใช้คำที่สั้นลง)"
    assert isinstance(await files.find_files(".env"), str)
    names = [h["name"] for h in await files.find_files(".key")]
    assert names == ["deck.key"]                       # Keynote ได้ คีย์ลับไม่ได้


async def test_find_files_kind_filter(home):
    assert [h["name"] for h in await files.find_files("o", kind="document")] == ["notes.md"]
    assert [h["name"] for h in await files.find_files("Doc", kind="folder")] == ["Documents"]


async def test_read_file_text_paging_and_folder(home):
    out = await files.read_file("~/Documents/ภาษี 2568.txt")
    assert "450,000" in out
    first = await files.read_file("~/Documents/notes.md", max_chars=12_000)
    assert "อ่านต่อด้วย offset=12000" in first
    last = await files.read_file("~/Documents/notes.md", offset=24_000)
    assert "ยังมีต่อ" not in last
    listing = await files.read_file("~")
    assert "Documents/" in listing and ".ssh" not in listing and "server.key" not in listing


@pytest.mark.parametrize("path", ["~/.ssh/id_rsa", "~/project/.env", "~/server.key", "/etc/passwd",
                                  "~/../../etc/hosts", "~/nope.txt"])
async def test_read_file_refuses(home, path):
    assert (await files.read_file(path)).startswith("ERROR")


async def test_symlink_out_of_home_is_refused(home, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside") / "secret.txt"
    outside.write_text("nope")
    (home / "link.txt").symlink_to(outside)
    assert (await files.read_file("~/link.txt")).startswith("ERROR: เข้าถึงได้เฉพาะ")


async def test_open_file_blocks_executables(home, monkeypatch):
    ran = []

    async def fake_run(*cmd, timeout=10.0):
        ran.append(cmd)
        return ""
    monkeypatch.setattr(files, "_is_mac", lambda: True)
    monkeypatch.setattr(files, "_run", fake_run)
    assert (await files.open_file("~/run.command")).startswith("ERROR")
    assert (await files.open_file("~/.ssh/id_rsa", reveal=True)).startswith("ERROR")
    assert "แล้ว" in await files.open_file("~/Documents/ภาษี 2568.txt")
    assert "แล้ว" in await files.open_file("~/run.command", reveal=True)
    assert ran == [("open", str(home / "Documents" / "ภาษี 2568.txt")), ("open", "-R", str(home / "run.command"))]


async def test_file_roots_setting_limits_access(home, monkeypatch):
    monkeypatch.setattr(settings, "file_roots", str(home / "Documents"))
    assert "450,000" in await files.read_file("~/Documents/ภาษี 2568.txt")
    assert (await files.read_file("~/deck.key")).startswith("ERROR: เข้าถึงได้เฉพาะ")


async def test_open_url_accepts_bare_domain(monkeypatch):
    ran = []

    async def fake_run(*cmd, timeout=10.0):
        ran.append(cmd)
        return ""
    monkeypatch.setattr(builtin, "_is_mac", lambda: True)
    monkeypatch.setattr(builtin, "_run", fake_run)
    assert "https://youtube.com" in await builtin.open_url("youtube.com")
    assert (await builtin.open_url("file:///etc/passwd")).startswith("ERROR")
    assert (await builtin.open_url("javascript:alert(1)")).startswith("ERROR")
    assert ran == [("open", "https://youtube.com")]


async def test_play_music_falls_back_to_youtube_and_passes_query_as_argv(monkeypatch):
    ran = []

    async def fake_run(*cmd, timeout=10.0):
        ran.append(cmd)
        return "NONE" if cmd[0] == "osascript" else ""

    async def no_file(query):
        return None

    async def first(query):
        return "dQw4w9WgXcQ"
    monkeypatch.setattr(media, "_is_mac", lambda: True)
    monkeypatch.setattr(media, "_run", fake_run)
    monkeypatch.setattr(media, "_play_file", no_file)
    monkeypatch.setattr(media, "_youtube_first", first)
    evil = 'x" & do shell script "rm -rf ~'
    out = await media.play_music(evil)
    assert "YouTube" in out
    script_call = ran[0]
    assert script_call[0] == "osascript" and script_call[3] == evil and evil not in script_call[2]
    assert ran[-1] == ("open", "https://www.youtube.com/watch?v=dQw4w9WgXcQ")


async def test_tools_registered_and_actions_gated(store):
    for name in ("find_files", "read_file", "open_file", "play_music", "music_control"):
        assert name in registry.tools
    assert registry.tools["open_file"].action and registry.tools["play_music"].action
    assert not registry.tools["read_file"].action and not registry.tools["find_files"].action
    ok, out = await registry.call("open_file", {"path": "~/x"}, ToolContext(store=store, allow_actions=False))
    assert not ok and "APRIL_ALLOW_ACTIONS" in out


def test_spotlight_query_strips_syntax_and_filters_kind():
    q = files.spotlight_query('ta"x*', "pdf", in_content=False)
    assert q == 'kMDItemFSName == "*tax*"cd && (kMDItemFSName == "*.pdf"c)'
    assert "kMDItemTextContent" in files.spotlight_query("ภาษี", "", in_content=True)


def test_icloud_drive_is_searchable_but_library_is_not(tmp_path):
    assert not files._hidden(tmp_path / "Library/Mobile Documents/com~apple~CloudDocs/a.pdf", tmp_path)
    assert files._hidden(tmp_path / "Library/Caches/a.pdf", tmp_path)
    assert files._hidden(tmp_path / "x/.git/a.pdf", tmp_path)
