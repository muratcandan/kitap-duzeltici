"""Second pass: words left untouched by pass 1 are re-evaluated with wider context."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["EPUB_FIXER_DATA_DIR"] = tempfile.mkdtemp(prefix="sp_test_")

import core.corrector as corrector
from core.corrector import SECOND_PASS_LEVELS
from core.llm_adapter import LLMResponse
from core.models import AppConfig, JobStats
from core.paths import app_data_dir
from core.pipeline import JobOptions, run_job
from tests.make_sample_epub import build_sample_epub

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ["EPUB_FIXER_DATA_DIR"])


def make_mock(pass1_calls: int):
    counter = {"n": 0}
    seen = []

    async def fake(self, system_prompt, user_prompt, max_retries=3):
        counter["n"] += 1
        items = json.loads(user_prompt)
        seen.append([it["word"] for it in items])
        # Pass 1 (first `pass1_calls` invocations): leave words untouched.
        # Pass 2: propose the real fix.
        if counter["n"] <= pass1_calls:
            out = [{"id": it["id"], "fix": it["word"]} for it in items]
        else:
            fixes = {"kan": "kam"}
            out = [{"id": it["id"], "fix": fixes.get(it["word"], it["word"])} for it in items]
        return LLMResponse(text=json.dumps(out, ensure_ascii=False), tokens_in=10, tokens_out=5)

    return fake, counter, seen


def reset_book(sample: Path) -> None:
    # Job caches live in the app data directory so a source folder can be
    # read-only (not beside the EPUB). Clear that shared cache between phases
    # so this test measures the second pass instead of replaying pass-one
    # checkpoints.
    shutil.rmtree(app_data_dir() / "jobs", ignore_errors=True)
    shutil.rmtree(DATA / "jobs", ignore_errors=True)
    for wd in sample.parent.glob(".work_*"):
        shutil.rmtree(wd, ignore_errors=True)


def main() -> None:
    sample = DATA / "book.epub"
    build_sample_epub(sample)

    # Determine how many LLM calls pass 1 makes (with second pass disabled).
    corrector.LLMAdapter.complete = make_mock(10**9)[0]
    opts0 = JobOptions(second_pass=False, apply_fixes=False, write_output=False, keep_workdir=True, scan_mode="deep")
    rep0 = run_job(sample, AppConfig(provider="ollama"), opts0, ROOT)
    pass1_calls = rep0.stats.llm_calls
    print(f"pass 1 çağrı sayısı: {pass1_calls}")
    reset_book(sample)

    # Now run with second pass enabled; pass 1 returns originals, pass 2 fixes.
    fake, counter, seen = make_mock(pass1_calls)
    corrector.LLMAdapter.complete = fake
    opts1 = JobOptions(second_pass=True, apply_fixes=False, write_output=False, keep_workdir=True, second_pass_radius=40, scan_mode="deep")
    report = run_job(sample, AppConfig(provider="ollama"), opts1, ROOT)

    upgraded = [p for p in report.proposals_detail if p.note == "ikinci geçiş"]
    print(f"ikinci geçiş yükseltmesi: {len(upgraded)}")
    assert upgraded, "ikinci geçiş hiçbir kelimeyi yükseltmedi"
    assert any(p.fixed_word == "kam" for p in upgraded), upgraded
    print("uyarılar:", report.stats.warnings)

    # --- seviyeler ve sınır ---
    labels = [row[0] for row in SECOND_PASS_LEVELS]
    assert labels == ["Kapalı", "Kısık", "Orta", "Geniş"], labels
    radii = [row[1] for row in SECOND_PASS_LEVELS]
    limits = [row[2] for row in SECOND_PASS_LEVELS]
    assert radii == sorted(radii), radii
    assert limits == sorted(limits), limits
    assert radii[0] == 0 and limits[0] == 0, "Kapalı seviyesi sıfır olmalı"

    # limit=1 -> ikinci geçişte yalnızca tek kelime sorulur
    reset_book(sample)
    fake2, counter2, seen2 = make_mock(pass1_calls)
    corrector.LLMAdapter.complete = fake2
    opts2 = JobOptions(
        second_pass=True,
        second_pass_radius=10,
        second_pass_limit=1,
        apply_fixes=False,
        write_output=False,
        keep_workdir=True,
        scan_mode="deep",
    )
    rep2 = run_job(sample, AppConfig(provider="ollama"), opts2, ROOT)
    second_pass_items = [w for batch in seen2[pass1_calls:] for w in batch]
    print("sınır=1 ikinci geçiş kelimeleri:", second_pass_items)
    assert len(second_pass_items) == 1, second_pass_items
    assert rep2.stats.llm_calls == pass1_calls + 1, rep2.stats.llm_calls

    # Kapalı seviye: hiç ikinci geçiş çağrısı yok
    assert JobOptions(second_pass=False).second_pass_limit == 0

    print("\nİKİNCİ GEÇİŞ TESTLERİ GEÇTİ ✅")

    shutil.rmtree(DATA, ignore_errors=True)


if __name__ == "__main__":
    main()
