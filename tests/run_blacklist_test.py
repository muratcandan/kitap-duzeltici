"""Blacklist learning: safety-rejected fixes are remembered and never re-applied."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["EPUB_FIXER_DATA_DIR"] = tempfile.mkdtemp(prefix="bl_test_")

import core.corrector as corrector
from core.llm_adapter import LLMResponse
from core.models import AppConfig
from core.pipeline import JobOptions, run_job
from core.user_dictionary import load_user_dictionary
from tests.make_sample_epub import build_sample_epub

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ["EPUB_FIXER_DATA_DIR"])


async def fake(self, system_prompt, user_prompt, max_retries=3):
    items = json.loads(user_prompt)
    out = []
    for it in items:
        if it["word"] == "kam":
            out.append({"id": it["id"], "fix": "tamamen-baska-bir-sey"})
        else:
            out.append({"id": it["id"], "fix": it["word"]})
    return LLMResponse(text=json.dumps(out, ensure_ascii=False), tokens_in=10, tokens_out=5)


def main() -> None:
    corrector.LLMAdapter.complete = fake

    sample = DATA / "book.epub"
    build_sample_epub(sample)

    opts = JobOptions(apply_fixes=False, write_output=False, keep_workdir=True, scan_mode="deep")
    report = run_job(sample, AppConfig(provider="ollama"), opts, ROOT)

    rejected = [p for p in report.proposals_detail if p.status == "rejected"]
    assert rejected, "güvenlik reddi üretilmedi"
    print(f"güvenlik reddi: {len(rejected)} öneri")

    ud = load_user_dictionary()
    assert ud.is_rejected("kam", "tamamen-baska-bir-sey"), "kara listeye eklenmedi"
    print(f"kara liste: {len(ud.rejected)} kayıt")

    # Second run: the blacklisted fix must not be applied even if proposed again.
    # (The LLM is mocked to propose it again; the blacklist filters it to 'unchanged'.)
    report2 = run_job(sample, AppConfig(provider="ollama"), opts, ROOT)
    kam_proposals = [p for p in report2.proposals_detail if p.original_word == "kam"]
    assert kam_proposals, "kam şüpheli olarak tespit edilmedi"
    assert all(p.status != "accepted" for p in kam_proposals), kam_proposals
    print("ikinci tarama: kara listedeki düzeltme uygulanmadı")

    shutil.rmtree(DATA, ignore_errors=True)
    print("\nKARA LİSTE TESTLERİ GEÇTİ ✅")


if __name__ == "__main__":
    main()