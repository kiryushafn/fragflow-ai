from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import threading
import time
from pathlib import Path
from urllib.parse import urlencode

import pytest
from aiohttp import FormData
from aiohttp.test_utils import TestClient, TestServer

from fragflow.bot.jobs import BotRenderManager
from fragflow.bot.storage import JobStorage
from fragflow.core.config import Settings
from fragflow.core.exceptions import RenderCancelled
from fragflow.miniapp.drafts import DraftManager, _save_upload
from fragflow.miniapp.errors import MiniAppError
from fragflow.miniapp.server import create_app

ROOT = Path(__file__).resolve().parents[2]
CLIP_SRC = ROOT / "assets" / "test_media" / "clips" / "clip_01.mp4"
MUSIC_SRC = ROOT / "assets" / "test_media" / "music" / "test_track.wav"
TOKEN = "123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw"


def _sign(fields: dict[str, str]) -> str:
    dcs = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", TOKEN.encode("utf-8"), hashlib.sha256).digest()
    return hmac.new(secret, dcs.encode("utf-8"), hashlib.sha256).hexdigest()


def _init_data(user_id: int = 1001, first_name: str = "Tester") -> str:
    user = {"id": user_id, "first_name": first_name, "username": f"user{user_id}"}
    fields = {
        "auth_date": str(int(time.time())),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": json.dumps(user, ensure_ascii=False, separators=(",", ":")),
    }
    fields["hash"] = _sign(fields)
    return urlencode(fields)


def _headers(user_id: int = 1001) -> dict[str, str]:
    return {"X-Telegram-Init-Data": _init_data(user_id)}


def _settings(tmp_path: Path, **overrides) -> Settings:
    base = dict(
        _env_file=None,
        project_root=tmp_path,
        storage_dir=tmp_path / "storage",
        tmp_dir=tmp_path / "tmp",
        output_dir=tmp_path / "output",
        assets_dir=tmp_path / "assets",
        telegram_bot_token=TOKEN,
        telegram_max_upload_mb=20,
        telegram_max_send_mb=50,
        max_parallel_renders=1,
    )
    base.update(overrides)
    return Settings(**base)


class FakeBot:
    def __init__(self) -> None:
        self.edits: list[dict] = []
        self.videos: list[dict] = []
        self.documents: list[dict] = []

    async def edit_message_text(self, **kwargs):
        self.edits.append(kwargs)
        return True

    async def send_video(self, **kwargs):
        self.videos.append(kwargs)
        return True

    async def send_document(self, **kwargs):
        self.documents.append(kwargs)
        return True


def _form(content: bytes, filename: str, content_type: str) -> FormData:
    form = FormData()
    form.add_field("file", content, filename=filename, content_type=content_type)
    return form


def _make_pipeline(captured: dict | None = None):
    def pipeline(request, work_dir, progress_callback=None, cancel_event=None):
        if captured is not None:
            captured["request"] = request
            captured["work_dir"] = Path(work_dir)
        for clip in request.clips:
            assert Path(clip).is_file(), clip
        if request.music:
            assert Path(request.music).is_file(), request.music
        progress_callback(0.5, "Рендер видео")
        out = Path(work_dir) / "result.mp4"
        out.write_bytes(b"fake-mp4-bytes" * 100)
        progress_callback(1.0, "Готово")
        return {
            "ok": True,
            "output": str(out),
            "duration": 10.0,
            "size_bytes": out.stat().st_size,
            "width": request.width,
            "height": request.height,
            "fps": request.fps,
            "style": request.style,
            "game": request.game,
            "segments": 3,
            "warnings": ["клипов мало"],
            "artifacts_dir": str(Path(work_dir) / "artifacts"),
            "timeline": {"segments": []},
            "report": {"internal": True},
        }

    return pipeline


class BytesReader:
    def __init__(self, data: bytes, delay: float = 0.0) -> None:
        self._data = data
        self._pos = 0
        self._delay = delay

    async def read_chunk(self, size: int = 256 * 1024) -> bytes:
        if self._delay:
            await asyncio.sleep(self._delay)
        if self._pos >= len(self._data):
            return b""
        chunk = self._data[self._pos : self._pos + size]
        self._pos += len(chunk)
        return chunk


def test_auth_static_and_dev_mode(tmp_path: Path) -> None:
    async def scenario() -> None:
        settings = _settings(tmp_path)
        storage = JobStorage(settings.storage_path)
        storage.ensure()
        manager = BotRenderManager(settings, storage, pipeline_fn=_make_pipeline())
        manager.bind_bot(FakeBot())
        app = create_app(settings, storage, manager)
        try:
            async with TestClient(TestServer(app)) as client:
                # health доступен без авторизации
                resp = await client.get("/api/health")
                assert resp.status == 200 and (await resp.json())["ok"] is True

                # без initData API закрыт
                resp = await client.get("/api/config")
                assert resp.status == 401
                data = await resp.json()
                assert data["ok"] is False and "Telegram" in data["error"]

                # подделанная подпись
                bad = {"X-Telegram-Init-Data": "auth_date=1&user=%7B%22id%22%3A1%7D&hash=deadbeef"}
                resp = await client.get("/api/config", headers=bad)
                assert resp.status == 401

                # dev-заголовок выключен по умолчанию
                resp = await client.get("/api/me", headers={"X-Dev-User-Id": "777"})
                assert resp.status == 401

                headers = _headers(1001)
                resp = await client.get("/api/config", headers=headers)
                assert resp.status == 200
                data = await resp.json()
                assert data["ok"] is True
                assert data["user"]["id"] == 1001
                assert data["limits"]["max_clips"] == 30
                assert data["durations"] == [15, 30, 45, 60, 90]
                assert data["fps"] == 30
                assert {"cs2", "valorant", "generic"} <= {g["code"] for g in data["games"]}
                assert {"clean", "aggressive", "smooth"} <= {s["code"] for s in data["styles"]}
                assert {f["code"] for f in data["formats"]} == {"16:9", "9:16", "1:1", "4:5"}
                assert data["dev_mode"] is False

                # initData можно передать query-параметром или Authorization: tma
                resp = await client.get("/api/config", params={"init_data": _init_data(1002)})
                assert resp.status == 200 and (await resp.json())["user"]["id"] == 1002
                resp = await client.get(
                    "/api/me", headers={"Authorization": f"tma {_init_data(1003)}"}
                )
                assert resp.status == 200
                me = await resp.json()
                assert me["user"]["id"] == 1003 and me["display_name"] == "Tester"
                assert me["active_job"] is None

                # статика и главная страница
                resp = await client.get("/")
                assert resp.status == 200
                html = await resp.text()
                assert "telegram-web-app.js" in html and "/static/app.js" in html
                resp = await client.get("/static/app.js")
                assert resp.status == 200
                assert "no-cache" in resp.headers.get("Cache-Control", "")
                js = await resp.text()
                assert "FRAGFLOW" in js and "X-Telegram-Init-Data" in js
                resp = await client.get("/static/styles.css")
                assert resp.status == 200 and "--tg-theme-bg-color" in await resp.text()

                # неизвестный метод API — JSON 404, а не HTML
                resp = await client.get("/api/nope", headers=headers)
                assert resp.status == 404
                data = await resp.json()
                assert data["ok"] is False and "не найден" in data["error"].lower()
        finally:
            await manager.shutdown()

    asyncio.run(scenario())


def test_dev_mode_allows_local_user_only(tmp_path: Path) -> None:
    async def scenario() -> None:
        settings = _settings(tmp_path, miniapp_dev_mode=True)
        storage = JobStorage(settings.storage_path)
        storage.ensure()
        manager = BotRenderManager(settings, storage, pipeline_fn=_make_pipeline())
        manager.bind_bot(FakeBot())
        app = create_app(settings, storage, manager)
        try:
            async with TestClient(TestServer(app)) as client:
                resp = await client.get("/api/me", headers={"X-Dev-User-Id": "777"})
                assert resp.status == 200
                data = await resp.json()
                assert data["user"]["id"] == 777 and data["active_job"] is None

                resp = await client.get("/api/me", params={"dev_user": "778"})
                assert resp.status == 200 and (await resp.json())["user"]["id"] == 778

                resp = await client.get("/api/config", headers={"X-Dev-User-Id": "777"})
                assert resp.status == 200 and (await resp.json())["dev_mode"] is True

                resp = await client.get("/api/me", headers={"X-Dev-User-Id": "abc"})
                assert resp.status == 400
                resp = await client.get("/api/me", headers={"X-Dev-User-Id": "0"})
                assert resp.status == 400
                resp = await client.get("/api/me")
                assert resp.status == 401

                # Если initData передан, он всё равно проверяется.
                bad = {"X-Telegram-Init-Data": "bad", "X-Dev-User-Id": "777"}
                resp = await client.get("/api/me", headers=bad)
                assert resp.status == 401
        finally:
            await manager.shutdown()

    asyncio.run(scenario())


def test_full_miniapp_flow_with_real_media_and_api_errors(tmp_path: Path) -> None:
    captured: dict = {}
    clip_bytes = CLIP_SRC.read_bytes()
    music_bytes = MUSIC_SRC.read_bytes()

    async def scenario() -> None:
        settings = _settings(tmp_path)
        storage = JobStorage(settings.storage_path)
        storage.ensure()
        bot = FakeBot()
        manager = BotRenderManager(settings, storage, pipeline_fn=_make_pipeline(captured))
        manager.bind_bot(bot)
        app = create_app(settings, storage, manager)
        h1, h2 = _headers(1001), _headers(2002)
        try:
            async with TestClient(TestServer(app)) as client:
                # --- черновик и параметры
                resp = await client.post(
                    "/api/drafts",
                    json={"game": "cs2", "style": "clean", "duration": 15, "format": "9:16"},
                    headers=h1,
                )
                assert resp.status == 201
                draft = (await resp.json())["draft"]
                did = draft["draft_id"]
                assert draft["duration"] == 15 and draft["format"] == "9:16"
                assert draft["width"] == 720 and draft["height"] == 1280
                assert draft["clips"] == [] and draft["music"] is None
                assert "user_id" in draft

                resp = await client.patch(
                    f"/api/drafts/{did}",
                    json={"style": "aggressive", "duration": 30, "game": "valorant"},
                    headers=h1,
                )
                assert resp.status == 200
                draft = (await resp.json())["draft"]
                assert draft["style"] == "aggressive" and draft["duration"] == 30
                assert draft["game"] == "valorant" and draft["format"] == "9:16"

                for bad_body in ({"duration": 25}, {"game": "nope"}, {"style": "x"}, {"format": "2:1"}):
                    resp = await client.patch(f"/api/drafts/{did}", json=bad_body, headers=h1)
                    assert resp.status == 400, bad_body
                resp = await client.patch(
                    f"/api/drafts/{did}", data="not-json", headers={**h1, "Content-Type": "application/json"}
                )
                assert resp.status == 400

                # чужой черновик недоступен
                resp = await client.get(f"/api/drafts/{did}", headers=h2)
                assert resp.status == 404
                resp = await client.patch(f"/api/drafts/{did}", json={"style": "smooth"}, headers=h2)
                assert resp.status == 404
                resp = await client.delete(f"/api/drafts/{did}", headers=h2)
                assert resp.status == 404

                # --- загрузка клипов: не видео, пустой multipart, затем 3 реальных клипа
                resp = await client.post(
                    f"/api/drafts/{did}/clips",
                    data=_form(b"hello", "notes.txt", "text/plain"),
                    headers=h1,
                )
                assert resp.status == 400
                assert "видеофайл" in (await resp.json())["error"].lower()

                resp = await client.post(f"/api/drafts/{did}/clips", json={"file": "x"}, headers=h1)
                assert resp.status == 400
                assert "multipart" in (await resp.json())["error"].lower()

                empty_form = FormData()
                empty_form.add_field(
                    "other", b"x", filename="x.bin", content_type="application/octet-stream"
                )
                resp = await client.post(f"/api/drafts/{did}/clips", data=empty_form, headers=h1)
                assert resp.status == 400 and "Не передан файл" in (await resp.json())["error"]
                resp = await client.post(
                    f"/api/drafts/{did}/clips", data={"note": "no file here"}, headers=h1
                )
                assert resp.status == 400 and "multipart" in (await resp.json())["error"].lower()

                resp = await client.post(
                    f"/api/drafts/{did}/clips",
                    data=_form(clip_bytes, "first.mp4", "video/mp4"),
                    headers=h2,
                )
                assert resp.status == 404  # чужой черновик не принимает файл

                for index in range(3):
                    resp = await client.post(
                        f"/api/drafts/{did}/clips",
                        data=_form(clip_bytes, f"clip_{index + 1}.mp4", "video/mp4"),
                        headers=h1,
                    )
                    assert resp.status == 201, await resp.text()
                    draft = (await resp.json())["draft"]
                    assert len(draft["clips"]) == index + 1
                assert [c["file"] for c in draft["clips"]] == [
                    "clip_001.mp4",
                    "clip_002.mp4",
                    "clip_003.mp4",
                ]
                assert draft["clips"][0]["width"] == 1280 and draft["clips"][0]["height"] == 720
                assert 5.5 <= draft["clips"][0]["duration"] <= 6.5
                assert draft["total_duration"] >= 16.5
                draft_dir = storage.draft_dir(1001, did)
                assert sorted(p.name for p in draft_dir.glob("clip_*")) == [
                    "clip_001.mp4",
                    "clip_002.mp4",
                    "clip_003.mp4",
                ]

                # удаление клипа и повторная загрузка переиспользуют свободный номер
                resp = await client.delete(f"/api/drafts/{did}/clips/2", headers=h1)
                assert resp.status == 200
                draft = (await resp.json())["draft"]
                assert len(draft["clips"]) == 2 and not (draft_dir / "clip_003.mp4").exists()
                resp = await client.delete(f"/api/drafts/{did}/clips/99", headers=h1)
                assert resp.status == 404
                resp = await client.delete(f"/api/drafts/{did}/clips/abc", headers=h1)
                assert resp.status == 400
                resp = await client.post(
                    f"/api/drafts/{did}/clips",
                    data=_form(clip_bytes, "third.mp4", "video/mp4"),
                    headers=h1,
                )
                assert resp.status == 201
                draft = (await resp.json())["draft"]
                assert [c["file"] for c in draft["clips"]] == [
                    "clip_001.mp4",
                    "clip_002.mp4",
                    "clip_003.mp4",
                ]

                # --- музыка: мусор отклоняется, реальный WAV принимается
                resp = await client.post(
                    f"/api/drafts/{did}/music",
                    data=_form(b"not really audio", "sound.mp3", "audio/mpeg"),
                    headers=h1,
                )
                assert resp.status == 400
                assert "не подошёл" in (await resp.json())["error"].lower()

                resp = await client.post(
                    f"/api/drafts/{did}/music",
                    data=_form(music_bytes, "test_track.wav", "audio/wav"),
                    headers=h1,
                )
                assert resp.status == 201, await resp.text()
                draft = (await resp.json())["draft"]
                music = draft["music"]
                assert music and music["file"] == "music.wav" and music["name"] == "test_track.wav"
                assert 19.0 <= music["duration"] <= 21.0

                resp = await client.delete(f"/api/drafts/{did}/music", headers=h1)
                assert resp.status == 200 and (await resp.json())["draft"]["music"] is None
                assert not (draft_dir / "music.wav").exists()
                resp = await client.post(
                    f"/api/drafts/{did}/music",
                    data=_form(music_bytes, "test_track.wav", "audio/wav"),
                    headers=h1,
                )
                assert resp.status == 201

                # --- запуск монтажа (без автоотправки в чат)
                resp = await client.post(
                    f"/api/drafts/{did}/start", json={"send_to_chat": False}, headers=h1
                )
                assert resp.status == 201, await resp.text()
                job = (await resp.json())["job"]
                jid = job["job_id"]
                assert job["job_id"].startswith("j") and job["status"] in {"queued", "running"}
                assert job["request"]["format"] == "9:16" and job["request"]["duration"] == 30
                assert job["request"]["game"] == "valorant" and job["request"]["style"] == "aggressive"
                assert job["request"]["clips"] == 3 and job["request"]["has_music"] is True
                assert not draft_dir.exists()  # исходники перенесены в папку задачи
                resp = await client.get(f"/api/drafts/{did}", headers=h1)
                assert resp.status == 404
                resp = await client.post(f"/api/drafts/{did}/start", headers=h1)
                assert resp.status == 404

                # --- опрос до завершения
                for _ in range(300):
                    resp = await client.get(f"/api/jobs/{jid}", headers=h1)
                    assert resp.status == 200
                    job = (await resp.json())["job"]
                    if job["status"] in {"done", "failed", "cancelled"} and not job["send_pending"]:
                        break
                    await asyncio.sleep(0.05)
                assert job["status"] == "done", job
                assert job["has_video"] is True and job["progress"] == 1.0
                assert job["send_pending"] is False and job["sent_to_chat"] is False
                assert job["send_to_chat"] is False
                assert job["result"]["duration"] == 10.0 and job["result"]["segments"] == 3
                assert job["result"]["warnings"] == ["клипов мало"]
                assert job["result"]["width"] == 720 and job["result"]["height"] == 1280
                # внутренние пути и тяжёлые артефакты не утекают клиенту
                assert "output" not in job["result"] and "artifacts_dir" not in job["result"]
                assert "report" not in job["result"] and "timeline" not in job["result"]

                request = captured["request"]
                assert request.width == 720 and request.height == 1280
                assert request.duration == 30 and request.fps == 30 and request.seed == 42
                assert request.game == "valorant" and request.style == "aggressive"
                assert request.format == "9:16" and request.order == "auto"
                assert len(request.clips) == 3 and all(Path(c).is_file() for c in request.clips)
                assert Path(request.clips[0]).parent == storage.job_dir(jid) / "source"
                assert request.music and Path(request.music).name == "music.wav"
                assert not bot.videos  # автоотправка выключена

                # --- чужой пользователь не видит задачу и её файлы
                for method, path in (
                    ("GET", f"/api/jobs/{jid}"),
                    ("GET", f"/api/jobs/{jid}/video"),
                    ("POST", f"/api/jobs/{jid}/cancel"),
                    ("POST", f"/api/jobs/{jid}/send"),
                ):
                    resp = await client.request(method, path, headers=h2)
                    assert resp.status == 404, (method, path, resp.status)

                # --- скачивание видео (заголовок и query-параметр init_data)
                resp = await client.get(f"/api/jobs/{jid}/video", headers=h1)
                assert resp.status == 200
                assert resp.headers["Content-Type"].startswith("video/mp4")
                assert "no-store" in resp.headers.get("Cache-Control", "")
                assert await resp.read() == b"fake-mp4-bytes" * 100
                resp = await client.get(f"/api/jobs/{jid}/video", params={"init_data": _init_data(1001)})
                assert resp.status == 200
                resp = await client.get(f"/api/jobs/{jid}/video")
                assert resp.status == 401

                # --- отправка в чат (по запросу) и повторная отправка
                resp = await client.post(f"/api/jobs/{jid}/send", headers=h1)
                assert resp.status == 200, await resp.text()
                data = await resp.json()
                assert data["sent_to_chat"] is True and data["job"]["sent_to_chat"] is True
                assert len(bot.videos) == 1 and bot.videos[0]["chat_id"] == 1001
                assert "FRAGFLOW AI" in bot.videos[0]["caption"]
                resp = await client.post(f"/api/jobs/{jid}/send", headers=h1)
                assert resp.status == 200 and len(bot.videos) == 2

                # --- список задач, активная задача, отмена завершённой
                resp = await client.get("/api/jobs", headers=h1)
                jobs = (await resp.json())["jobs"]
                assert any(j["job_id"] == jid for j in jobs)
                assert all(set(j) >= {"job_id", "status", "progress", "has_video"} for j in jobs)
                resp = await client.get("/api/jobs?active=1", headers=h1)
                assert (await resp.json())["job"] is None
                resp = await client.post(f"/api/jobs/{jid}/cancel", headers=h1)
                assert resp.status == 200
                data = await resp.json()
                assert data["status"] == "finished" and data["job"]["status"] == "done"
                resp = await client.get("/api/jobs/j-does-not-exist", headers=h1)
                assert resp.status == 404

                # --- второй пользователь: автоотправка в чат включена по умолчанию
                resp = await client.post("/api/drafts", json={"duration": 15}, headers=h2)
                assert resp.status == 201
                did2 = (await resp.json())["draft"]["draft_id"]
                resp = await client.post(
                    f"/api/drafts/{did2}/clips",
                    data=_form(clip_bytes, "c.mp4", "video/mp4"),
                    headers=h2,
                )
                assert resp.status == 201
                resp = await client.post(f"/api/drafts/{did2}/start", headers=h2)
                assert resp.status == 201, await resp.text()
                job2 = (await resp.json())["job"]
                jid2 = job2["job_id"]
                assert job2["send_to_chat"] is True
                for _ in range(300):
                    resp = await client.get(f"/api/jobs/{jid2}", headers=h2)
                    job2 = (await resp.json())["job"]
                    if job2["status"] in {"done", "failed", "cancelled"} and not job2["send_pending"]:
                        break
                    await asyncio.sleep(0.05)
                assert job2["status"] == "done", job2
                assert job2["sent_to_chat"] is True and job2["send_pending"] is False
                assert any(v["chat_id"] == 2002 for v in bot.videos)
                resp = await client.get(f"/api/jobs/{jid2}", headers=h1)
                assert resp.status == 404
        finally:
            await manager.shutdown()

    asyncio.run(scenario())


def test_upload_limits_and_parallel_uploads_and_ttl(tmp_path: Path) -> None:
    async def scenario() -> None:
        # --- лимит размера файла (настройка 1 МБ)
        settings = _settings(tmp_path, telegram_max_upload_mb=1, miniapp_draft_ttl_hours=1)
        storage = JobStorage(settings.storage_path)
        storage.ensure()
        manager = BotRenderManager(settings, storage, pipeline_fn=_make_pipeline())
        manager.bind_bot(FakeBot())
        drafts = DraftManager(settings, storage)
        app = create_app(settings, storage, manager, draft_manager=drafts)
        try:
            async with TestClient(TestServer(app)) as client:
                resp = await client.post("/api/drafts", json={}, headers=_headers(1001))
                assert resp.status == 201
                did = (await resp.json())["draft"]["draft_id"]

                too_big = b"\x00" * (1024 * 1024 + 512 * 1024)
                resp = await client.post(
                    f"/api/drafts/{did}/clips",
                    data=_form(too_big, "big.mp4", "video/mp4"),
                    headers=_headers(1001),
                )
                assert resp.status == 413
                data = await resp.json()
                assert data["ok"] is False and "1 МБ" in data["error"]
                # отклонённый файл не остался на диске
                draft_dir = storage.draft_dir(1001, did)
                assert not list(draft_dir.glob("clip_*"))

                # --- параллельные загрузки одного пользователя сериализуются
                clip_bytes = CLIP_SRC.read_bytes()
                results = await asyncio.gather(
                    *(
                        drafts.add_clip(
                            1001, did, f"parallel_{i}.mp4", "video/mp4", BytesReader(clip_bytes, delay=0.02)
                        )
                        for i in range(3)
                    )
                )
                draft = await drafts.get(1001, did)
                assert len(draft.clips) == 3
                assert sorted(c.file for c in draft.clips) == [
                    "clip_001.mp4",
                    "clip_002.mp4",
                    "clip_003.mp4",
                ]
                assert sorted(c.name for c in draft.clips) == [
                    "parallel_0.mp4",
                    "parallel_1.mp4",
                    "parallel_2.mp4",
                ]
                for clip in draft.clips:
                    assert (draft_dir / clip.file).is_file()
                assert all(r is not None for r in results)

                # --- TTL черновика: просроченный удаляется вместе с файлами
                draft.updated_at = time.time() - 2 * 3600
                with pytest.raises(MiniAppError) as exc_info:
                    await drafts.get(1001, did)
                assert exc_info.value.status == 404
                assert not draft_dir.exists()

                # --- прямая проверка _save_upload: пустой файл и превышение лимита
                class EmptyReader:
                    async def read_chunk(self, size: int = 256 * 1024) -> bytes:
                        return b""

                with pytest.raises(MiniAppError) as exc_info:
                    await _save_upload(EmptyReader(), tmp_path / "empty.bin", 10, 1)
                assert "пустой" in exc_info.value.message.lower()
                assert not (tmp_path / "empty.bin").exists()

                class BigReader:
                    async def read_chunk(self, size: int = 256 * 1024) -> bytes:
                        self.done = getattr(self, "done", False)
                        if self.done:
                            return b""
                        self.done = True
                        return b"x" * 2048

                with pytest.raises(MiniAppError) as exc_info:
                    await _save_upload(BigReader(), tmp_path / "big.bin", 1024, 1)
                assert exc_info.value.status == 413
                assert not (tmp_path / "big.bin").exists()
        finally:
            await manager.shutdown()

    asyncio.run(scenario())


def test_active_job_conflict_and_cancel_via_api(tmp_path: Path) -> None:
    started = threading.Event()
    clip_bytes = CLIP_SRC.read_bytes()

    def blocking_pipeline(request, work_dir, progress_callback=None, cancel_event=None):
        started.set()
        if cancel_event is not None and cancel_event.wait(timeout=10):
            raise RenderCancelled("Рендер отменён пользователем")
        raise AssertionError("Задача должна была быть отменена тестом")

    async def scenario() -> None:
        settings = _settings(tmp_path)
        storage = JobStorage(settings.storage_path)
        storage.ensure()
        manager = BotRenderManager(settings, storage, pipeline_fn=blocking_pipeline)
        manager.bind_bot(FakeBot())
        app = create_app(settings, storage, manager)
        headers = _headers(1001)
        try:
            async with TestClient(TestServer(app)) as client:
                resp = await client.post("/api/drafts", json={"duration": 15}, headers=headers)
                did = (await resp.json())["draft"]["draft_id"]
                resp = await client.post(
                    f"/api/drafts/{did}/clips",
                    data=_form(clip_bytes, "a.mp4", "video/mp4"),
                    headers=headers,
                )
                assert resp.status == 201
                resp = await client.post(f"/api/drafts/{did}/start", json={"send_to_chat": False}, headers=headers)
                assert resp.status == 201
                job1 = (await resp.json())["job"]
                jid1 = job1["job_id"]

                for _ in range(300):
                    if started.is_set():
                        break
                    await asyncio.sleep(0.02)
                assert started.is_set()

                resp = await client.get("/api/jobs?active=1", headers=headers)
                active = (await resp.json())["job"]
                assert active and active["job_id"] == jid1 and active["status"] == "running"
                resp = await client.get("/api/me", headers=headers)
                assert (await resp.json())["active_job"]["job_id"] == jid1

                # Второй черновик можно собрать, но запустить монтаж — 409
                resp = await client.post("/api/drafts", json={"duration": 15}, headers=headers)
                did2 = (await resp.json())["draft"]["draft_id"]
                resp = await client.post(
                    f"/api/drafts/{did2}/clips",
                    data=_form(clip_bytes, "b.mp4", "video/mp4"),
                    headers=headers,
                )
                assert resp.status == 201
                resp = await client.post(f"/api/drafts/{did2}/start", headers=headers)
                assert resp.status == 409
                error = (await resp.json())["error"]
                assert jid1 in error and "активная задача" in error.lower()
                # Черновик не пострадал — файлы на месте
                assert (storage.draft_dir(1001, did2) / "clip_001.mp4").is_file()
                resp = await client.post(
                    f"/api/drafts/{did2}/start", json={"send_to_chat": "yes"}, headers=headers
                )
                assert resp.status == 400

                # Отмена выполняющейся задачи
                resp = await client.post(f"/api/jobs/{jid1}/cancel", headers=headers)
                assert resp.status == 200
                data = await resp.json()
                assert data["status"] in {"cancelling", "cancelled"}
                for _ in range(300):
                    resp = await client.get(f"/api/jobs/{jid1}", headers=headers)
                    job = (await resp.json())["job"]
                    if job["status"] == "cancelled":
                        break
                    await asyncio.sleep(0.05)
                assert job["status"] == "cancelled" and job["has_video"] is False
                resp = await client.get(f"/api/jobs/{jid1}/video", headers=headers)
                assert resp.status == 409
                resp = await client.post(f"/api/jobs/{jid1}/send", headers=headers)
                assert resp.status == 409
                resp = await client.get("/api/jobs?active=1", headers=headers)
                assert (await resp.json())["job"] is None

                # После отмены слот свободен — второй черновик запускается
                manager._pipeline = _make_pipeline()
                resp = await client.post(
                    f"/api/drafts/{did2}/start", json={"send_to_chat": False}, headers=headers
                )
                assert resp.status == 201, await resp.text()
                jid2 = (await resp.json())["job"]["job_id"]
                for _ in range(300):
                    resp = await client.get(f"/api/jobs/{jid2}", headers=headers)
                    job2 = (await resp.json())["job"]
                    if job2["status"] == "done" and not job2["send_pending"]:
                        break
                    await asyncio.sleep(0.05)
                assert job2["status"] == "done"
        finally:
            await manager.shutdown()

    asyncio.run(scenario())
