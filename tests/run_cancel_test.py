"""Kullanıcı 'Durdur' dediğinde işlem güvenli biçimde iptal edilmeli."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["EPUB_FIXER_DATA_DIR"] = tempfile.mkdtemp(prefix="cancel_test_")

import core.corrector as corrector
from core.llm_adapter import LLMResponse
from core.models import AppConfig, JobCancelled
from core.pipeline import JobOptions, finish_job, run_job
from tests.make_sample_epub import build_sample_epub

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ["EPUB_FIXER_DATA_DIR"])


async def fake_complete(self, system_prompt, user_prompt, max_retries=3):
    items = json.loads(user_prompt)
    out = [{"id": it["id"], "fix": it["word"]} for it in items]
    return LLMResponse(text=json.dumps(out, ensure_ascii=False), tokens_in=1, tokens_out=1)


def clear(book: Path) -> None:
    for p in (book.with_suffix(".job.db"), book.with_name(book.stem + "_fixed.epub")):
        if p.exists():
            p.unlink()
    for wd in book.parent.glob(".work_*"):
        shutil.rmtree(wd, ignore_errors=True)


def main() -> None:
    sample = DATA / "book.epub"
    build_sample_epub(sample)
    corrector.LLMAdapter.complete = fake_complete

    # 1) İş başlamadan durdurma isteği: hiç yazmadan JobCancelled
    clear(sample)
    event = threading.Event()
    event.set()
    opts = JobOptions(
        scan_mode="deep",
        dry_run=False,
        second_pass=False,
        cancel_event=event,
    )
    try:
        run_job(sample, AppConfig(provider="ollama"), opts, ROOT)
    except JobCancelled:
        pass
    else:
        raise AssertionError("Durdurma isteği yok sayıldı")
    assert not sample.with_name(sample.stem + "_fixed.epub").exists(), "iptal edilen iş çıktı yazdı"
    print("1) baştan durdurma: çıktı yok ✅")

    # 2) LLM sırasında durdurma: ilk paketten sonra işlem kesilmeli
    clear(sample)

    class CancelAfterFirst(threading.Event):
        pass

    cancel = threading.Event()
    calls = {"n": 0}

    async def fake_then_cancel(self, system_prompt, user_prompt, max_retries=3):
        calls["n"] += 1
        cancel.set()  # kullanıcı düğmeye bastı
        items = json.loads(user_prompt)
        out = [{"id": it["id"], "fix": it["word"]} for it in items]
        return LLMResponse(text=json.dumps(out, ensure_ascii=False), tokens_in=1, tokens_out=1)

    corrector.LLMAdapter.complete = fake_then_cancel
    opts2 = JobOptions(
        scan_mode="deep",
        dry_run=False,
        second_pass=False,
        cancel_event=cancel,
    )
    config = AppConfig(provider="ollama", batch_size=1, max_concurrency=1)
    try:
        run_job(sample, config, opts2, ROOT)
    except JobCancelled:
        pass
    else:
        raise AssertionError("LLM sırasında durdurma yok sayıldı")
    assert calls["n"] < 10, f"durdurma çok geç: {calls['n']} istek"
    assert not sample.with_name(sample.stem + "_fixed.epub").exists(), "iptal edilen iş çıktı yazdı"
    print(f"2) LLM sırasında durdurma: {calls['n']} istekten sonra kesildi ✅")

    # 3) İkinci faz (onay sonrası) durdurma
    clear(sample)
    corrector.LLMAdapter.complete = fake_complete
    phase1 = JobOptions(
        scan_mode="deep",
        dry_run=False,
        apply_fixes=False,
        write_output=False,
        keep_workdir=True,
    )
    report = run_job(sample, AppConfig(provider="ollama"), phase1, ROOT)
    assert report.work_dir, "hazırlık dizini yok"
    assert report.proposals_detail, "öneri yok"

    stop = threading.Event()
    stop.set()
    phase2 = JobOptions(
        scan_mode="deep",
        dry_run=False,
        cancel_event=stop,
    )
    try:
        finish_job(report, None, phase2, ROOT)
    except JobCancelled:
        pass
    else:
        raise AssertionError("ikinci fazda durdurma yok sayıldı")
    assert not sample.with_name(sample.stem + "_fixed.epub").exists(), "iptal edilen iş çıktı yazdı"
    print("3) onay sonrası durdurma: çıktı yok ✅")

    clear(sample)
    print("\nDURDURMA TESTLERİ GEÇTİ ✅")
    shutil.rmtree(DATA, ignore_errors=True)


if __name__ == "__main__":
    main()
