from __future__ import annotations

from pathlib import Path

import pytest

from fragflow.core.exceptions import MediaError
from fragflow.bot.storage import JobStorage


def test_job_storage_moves_draft_to_job_and_cleans_draft(tmp_path: Path) -> None:
    storage = JobStorage(tmp_path)
    storage.ensure()
    draft_id = storage.new_draft_id()
    draft = storage.draft_dir(1001, draft_id)
    draft.mkdir(parents=True, exist_ok=True)
    (draft / "clip_001.mp4").write_bytes(b"clip-one")
    (draft / "clip_002.mp4").write_bytes(b"clip-two")
    (draft / "music.wav").write_bytes(b"music")

    job_id = storage.new_job_id()
    clips, music = storage.prepare_job_sources(
        job_id, draft, ["clip_001.mp4", "clip_002.mp4"], "music.wav"
    )

    assert job_id.startswith("j")
    assert len(clips) == 2 and all(p.is_file() for p in clips)
    assert music is not None and music.is_file()
    assert all(p.parent == storage.job_dir(job_id) / "source" for p in clips)
    assert (storage.job_dir(job_id) / "artifacts").is_dir()
    assert not draft.exists()
    assert not (storage.jobs_dir.parent / "drafts" / "1001").exists()


def test_job_storage_rejects_missing_or_traversal_files(tmp_path: Path) -> None:
    storage = JobStorage(tmp_path)
    storage.ensure()
    draft = storage.draft_dir(7, "draft1")
    draft.mkdir(parents=True, exist_ok=True)
    (draft / "clip_001.mp4").write_bytes(b"ok")

    with pytest.raises(MediaError):
        storage.prepare_job_sources("jbad1", draft, ["../secret.mp4"])
    assert not storage.job_dir("jbad1").exists()

    with pytest.raises(MediaError):
        storage.prepare_job_sources("jbad2", draft, ["clip_001.mp4", "missing.mp4"])
    # Ни один файл не должен быть перенесён при ошибке валидации.
    assert (draft / "clip_001.mp4").is_file()
    assert not storage.job_dir("jbad2").exists()

    with pytest.raises(MediaError):
        storage.prepare_job_sources("jbad3", draft, [])


def test_job_storage_cleanup_is_idempotent(tmp_path: Path) -> None:
    storage = JobStorage(tmp_path)
    storage.cleanup_draft(1, "does-not-exist")
    storage.cleanup_draft(1, "../../bad")
    assert storage.draft_dir(1, "../../bad").parent == storage.drafts_dir / "1"
