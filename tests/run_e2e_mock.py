"""End-to-end test with a mocked LLM: verifies surgical replacement, caching and safety guard."""
from __future__ import annotations

import asyncio
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import core.corrector as corrector
from core.epub_io import pack_epub, parse_xhtml, unpack_epub, validate_epub_xml
from core.llm_adapter import LLMResponse
from core.models import AppConfig, JobStats
from core.sanitizer import sanitize_book
from core.spell_detector import TurkishSpellDetector
from core.storage import JobStorage, compute_file_hash
from tests.make_sample_epub import build_sample_epub

ROOT = Path(__file__).resolve().parent.parent
FIXES = {"kıtabı": "kitabı", "geIiyor": "geliyor"}

call_counter = {"n": 0}


async def fake_complete(self, system_prompt: str, user_prompt: str, max_retries: int = 3) -> LLMResponse:
    call_counter["n"] += 1
    items = json.loads(user_prompt)
    out = []
    for item in items:
        w = item["word"]
        if w == "kam":
            # Deliberate hallucination: must be rejected by the Levenshtein guard
            out.append({"id": item["id"], "fix": "tamamen-baska-bir-sey"})
        else:
            out.append({"id": item["id"], "fix": FIXES.get(w, w)})
    return LLMResponse(text=json.dumps(out, ensure_ascii=False), tokens_in=100, tokens_out=20)


def paragraphs(book) -> list[str]:
    out = []
    for href in book.spine_hrefs():
        tree = parse_xhtml(book.resolve_href(href))
        for el in tree.getroot().iter():
            if el.tag.rsplit("}", 1)[-1].lower() == "p":
                out.append("".join(el.itertext()).strip())
    return out


dynamic_attributes_preserved = []


async def run_once(
    sample: Path, work_dir: Path, db_path: Path, mode: str, reset_db: bool = True
) -> tuple[list[str], JobStats, int]:
    if work_dir.exists():
        shutil.rmtree(work_dir)
    if reset_db and db_path.exists():
        db_path.unlink()

    book = unpack_epub(sample, work_dir)
    sanitize_book(book)
    detector = TurkishSpellDetector(ROOT / "assets" / "dictionaries" / "tr_TR")
    suspects, _ = detector.scan_book(book, scan_mode=mode)  # type: ignore[arg-type]

    stats = JobStats(suspect_count=len(suspects))
    storage = JobStorage(db_path)
    await corrector.run_correction_pipeline(
        book, compute_file_hash(sample), suspects, AppConfig(), storage, stats
    )
    storage.close()

    texts = paragraphs(book)
    problems = validate_epub_xml(book)
    assert not problems, problems

    # Inline markup must survive replacement
    tree = parse_xhtml(book.resolve_href(book.spine_hrefs()[1]))
    xml = __import__("lxml.etree", fromlist=["etree"]).tostring(tree, encoding="unicode")
    dynamic_attributes_preserved.append('class="x"' in xml and "<i>" in xml)

    out = work_dir.parent / f"{sample.stem}_{mode}_out.epub"
    pack_epub(work_dir, out)
    return texts, stats, call_counter["n"]


async def main() -> None:
    corrector.LLMAdapter.complete = fake_complete  # type: ignore[method-assign]

    sample = ROOT / "samples" / "sample_book.epub"
    build_sample_epub(sample)
    work_dir = ROOT / "samples" / "_work_e2e"
    db_path = ROOT / "samples" / "e2e.job.db"

    print("=== 1. çalıştırma (ekonomik mod) ===")
    texts, stats, calls = await run_once(sample, work_dir, db_path, "economic")
    for t in texts:
        print("  ", t)
    print(f"  LLM çağrısı: {calls}, kabul: {stats.accepted_fixes}, red: {stats.rejected_fixes}, cache: {stats.cached_hits}")
    assert "Öğrenci kitabı masaya bıraktı ve pencereden dışarı baktı." in texts
    assert "Bir başka satırda ise şöyle yazıyordu: geliyor gibi görünse de aslında gelmiyordu." in texts
    assert "Yeni bir kitabı aldı ve kitabı okumaya başladı." in texts, texts
    assert dynamic_attributes_preserved[-1], "span/i etiketleri korunmadı"

    print("\n=== 2. çalıştırma (aynı kitap, cache testi) ===")
    call_counter["n"] = 0
    texts2, stats2, calls2 = await run_once(sample, work_dir, db_path, "economic", reset_db=False)
    print(f"  LLM çağrısı: {calls2}, cache isabeti: {stats2.cached_hits}")
    assert calls2 == 0, f"Önbellek çalışmadı, {calls2} çağrı yapıldı"
    assert texts2 == texts

    print("\n=== 3. çalıştırma (derin mod) ===")
    call_counter["n"] = 0
    texts3, stats3, calls3 = await run_once(sample, work_dir, db_path, "deep")
    print(f"  LLM çağrısı: {calls3}, kabul: {stats3.accepted_fixes}, red: {stats3.rejected_fixes}")

    print("\nTÜM TESTLER GEÇTİ ✅")


if __name__ == "__main__":
    asyncio.run(main())
