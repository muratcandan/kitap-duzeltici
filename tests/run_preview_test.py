"""Preview workflow test: phase 1 must not write, phase 2 writes only selected ids."""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import core.corrector as corrector
from core.epub_io import parse_xhtml
from core.llm_adapter import LLMResponse
from core.models import AppConfig
from core.pipeline import JobOptions, finish_job, run_job
from tests.make_sample_epub import build_sample_epub

ROOT = Path(__file__).resolve().parent.parent
FIXES = {"kıtabı": "kitabı", "geIiyor": "geliyor"}


async def fake_complete(self, system_prompt: str, user_prompt: str, max_retries: int = 3) -> LLMResponse:
    items = json.loads(user_prompt)
    out = [
        {"id": item["id"], "fix": FIXES.get(item["word"], item["word"])}
        for item in items
    ]
    return LLMResponse(text=json.dumps(out, ensure_ascii=False), tokens_in=10, tokens_out=5)


def all_text(book) -> str:
    parts = []
    for href in book.spine_hrefs():
        tree = parse_xhtml(book.resolve_href(href))
        parts.append("".join(tree.getroot().itertext()))
    return "\n".join(parts)


def main() -> None:
    corrector.LLMAdapter.complete = fake_complete  # type: ignore[method-assign]

    sample = ROOT / "samples" / "preview_book.epub"
    build_sample_epub(sample)
    output = sample.with_name("preview_book_fixed.epub")
    work_dir = sample.parent / ".work_preview_book"
    db_path = sample.with_suffix(".job.db")
    for stale in (output, work_dir):
        if stale.is_dir():
            shutil.rmtree(stale)
        elif stale.exists():
            stale.unlink()
    if db_path.exists():
        db_path.unlink()

    config = AppConfig()
    phase1_options = JobOptions(apply_fixes=False, write_output=False, keep_workdir=True)
    phase1_progress = []

    print("=== 1. faz: öneriler toplanıyor ===")
    report = run_job(
        sample,
        config,
        phase1_options,
        ROOT,
        progress_detail=lambda _msg, _sec, percent: phase1_progress.append(percent),
    )
    proposals = [p for p in report.proposals_detail if p.status != "unchanged"]

    assert report.work_dir, "1. faz çalışma dizinini korumadı"
    assert Path(report.work_dir).is_dir(), report.work_dir
    assert not output.exists(), "1. faz çıktı dosyası yazmamalı"
    assert proposals, "öneri üretilmedi"
    assert not report.applied_fixes, report.applied_fixes
    assert phase1_progress and phase1_progress[-1] == 100, phase1_progress
    assert phase1_progress == sorted(phase1_progress), phase1_progress

    chapter1 = (Path(report.work_dir) / "OEBPS" / "chapter1.xhtml").read_text("utf-8")
    assert "kıtabı" in chapter1, "1. faz metni değiştirmiş"
    print(f"  {len(proposals)} öneri, dosya değişmedi, çalışma dizini korundu")

    originals = {p.original_word for p in proposals}
    assert "kıtabı" in originals and "geIiyor" in originals, originals
    # kıtabı hem yerel hem model tarafından önerilebilir; hepsini seçiyoruz.
    chosen = {p.suspect_id for p in proposals if p.original_word == "kıtabı"}
    print(f"  seçilen: {len(chosen)} / {len(proposals)} (yalnızca 'kıtabı')")

    print("\n=== 2. faz: yalnızca seçilenler yazılıyor ===")
    finish_options = JobOptions(apply_fixes=True, write_output=True)
    work_path = Path(report.work_dir)
    phase2_progress = []
    report = finish_job(
        report,
        chosen,
        finish_options,
        ROOT,
        progress_detail=lambda _msg, _sec, percent: phase2_progress.append(percent),
    )

    assert output.exists(), "2. faz çıktıyı yazmadı"
    assert report.applied_fixes == len(chosen), (report.applied_fixes, len(chosen))
    assert not work_path.exists(), "2. faz hazırlık dizinini temizlemedi"
    assert phase2_progress and phase2_progress[-1] == 100, phase2_progress
    assert phase2_progress == sorted(phase2_progress), phase2_progress

    from core.epub_io import unpack_epub

    check_dir = sample.parent / "_check_preview_out"
    book = unpack_epub(output, check_dir)
    text = all_text(book)
    shutil.rmtree(check_dir, ignore_errors=True)

    assert "kitabı" in text, "seçilen düzeltme yazılmadı"
    assert "kıtabı" not in text, "seçilen düzeltmeden eski hâli kaldı"
    assert "geIiyor" in text, "seçilmeyen düzeltme yine de yazılmış"
    print("  seçilen düzeltme yazıldı, seçilmeyen korundu")

    for stale in (output,):
        if stale.exists():
            stale.unlink()

    print("\nÖNİZLEME TESTLERİ GEÇTİ ✅")


if __name__ == "__main__":
    main()
