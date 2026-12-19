"""Command line front-end.

Examples:
    .venv/bin/python cli.py kitap.epub --key AIza...
    .venv/bin/python cli.py kitap.epub --dry-run          # sadece tarama, 0 token
    .venv/bin/python cli.py ./kitaplar/                   # klasördeki tüm kitaplar
    .venv/bin/python cli.py --undo                        # son işlemi geri al
    GEMINI_API_KEY=... .venv/bin/python cli.py kitap.epub
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from core.corrector import SECOND_PASS_LEVELS
from core.models import AppConfig
from core.pipeline import JobOptions, estimate_cost, run_job

ROOT = Path(__file__).resolve().parent

DEFAULT_MODELS = {
    "gemini": "gemini-3.1-flash-lite",
    "deepseek": "deepseek-chat",
    "claude": "claude-3-5-haiku-latest",
    "openai": "gpt-4o-mini",
    "ollama": "qwen2.5:7b",
    "custom": "",
}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Kindle Türkçe EPUB OCR düzeltici",
    )
    p.add_argument("epub", nargs="?", default="", help="Düzeltilecek EPUB dosyası veya klasörü")
    p.add_argument("--key", default=os.environ.get("GEMINI_API_KEY", ""), help="API anahtarı")
    p.add_argument("--provider", default="gemini", choices=["gemini", "deepseek", "claude", "openai", "ollama", "custom"])
    p.add_argument("--model", default="", help="Boş bırakılırsa sağlayıcının varsayılanı kullanılır")
    p.add_argument("--base-url", default="")
    p.add_argument("--mode", default="economic", choices=["economic", "deep"])
    p.add_argument("--dry-run", action="store_true", help="Sadece tara, API'ye hiç gitme")
    p.add_argument(
        "--local-only",
        action="store_true",
        help="Yalnızca sözlük ve OCR kurallarıyla düzelt; LLM kullanma",
    )
    p.add_argument("--no-chapters", action="store_true", help="Bölümlere ayırma")
    p.add_argument(
        "--no-format-headings",
        action="store_true",
        help="Başlıkları algılama/kalınlaştırma kapalı",
    )
    p.add_argument(
        "--heading-llm",
        action="store_true",
        help="Başlıklarda yapay zeka ikinci geçişini aç (küçük ek maliyet)",
    )
    p.add_argument(
        "--no-layout-fix",
        action="store_true",
        help="Görsel/CSS/manifest düzen onarımını kapat",
    )
    p.add_argument(
        "--no-link-fix",
        action="store_true",
        help="Dipnot ve iç bağlantı onarımını kapat",
    )
    p.add_argument("--max-level", type=int, default=2, help="Bölüm sayılan en derin başlık (varsayılan h2)")
    p.add_argument("--batch-size", type=int, default=25)
    p.add_argument("--concurrency", type=int, default=4)
    p.add_argument("-o", "--output", default="")
    p.add_argument("--report", default="", help="JSON rapor dosyası")
    p.add_argument("--report-dir", default="", help="HTML/CSV raporlarının klasörü")
    p.add_argument("--no-report", action="store_true", help="HTML/CSV raporu yazma")
    p.add_argument("--no-backup", action="store_true", help="Geri alma için yedek alma")
    p.add_argument("--no-user-dict", action="store_true", help="Kişisel sözlüğü yok say")
    p.add_argument(
        "--second-pass",
        nargs="?",
        const="high",
        choices=["off", "low", "medium", "high"],
        default="off",
        help=(
            "İkinci geçiş seviyesi: off | low | medium | high "
            "(değer verilmezse high). Kelimeyi daha geniş bağlamla yeniden "
            "değerlendirir; daha isabetli, daha pahalı."
        ),
    )
    p.add_argument("--no-metadata", action="store_true", help="Metadata tamamlamayı kapat")
    p.add_argument("--convert-epub3", action="store_true", help="EPUB 2'yi EPUB 3'e dönüştür (deneysel)")
    p.add_argument("--second-pass-radius", type=int, default=0, help="İkinci geçiş bağlam yarıçapını geçersiz kıl (kelime)")
    p.add_argument("--second-pass-limit", type=int, default=-1, help="İkinci geçiş kelime sayısı sınırını geçersiz kıl (-1 = seviye varsayılanı)")
    p.add_argument("--user-dict", default="", help="Kişisel sözlük dosyası (JSON)")
    p.add_argument("--keep-workdir", action="store_true")
    p.add_argument("--undo", action="store_true", help="Son işlemi geri al")
    p.add_argument(
        "--build-corpus",
        default="",
        help="Temiz EPUB/TXT klasöründen yerel frekans ve 2-gram derlemi oluştur",
    )
    p.add_argument(
        "--download-corpus",
        action="store_true",
        help="Açık Türkçe kelime frekans derlemini indirip tr_TR sözlüğüyle filtrele",
    )
    p.add_argument("--check", action="store_true", help="Sadece API bağlantısını test et")
    p.add_argument(
        "--list-models", action="store_true", help="Hesaptaki modelleri listele ve öneriyi göster"
    )
    return p


def _list_models(args) -> int:
    import asyncio

    from core.llm_adapter import LLMAdapter

    config = AppConfig(
        provider=args.provider,  # type: ignore[arg-type]
        api_key=args.key,
        model="",
        base_url=args.base_url,
    )
    adapter = LLMAdapter(config)
    try:
        models = asyncio.run(adapter.list_models())
    except Exception as exc:  # noqa: BLE001
        print(f"BAŞARISIZ: {exc}")
        return 1
    if not models:
        print("Kullanılabilir model bulunamadı.")
        return 1
    best = adapter.pick_best_model(models)
    for m in sorted(models):
        print(("* " if m == best else "  ") + m)
    print(f"\nÖnerilen: {best}")
    return 0


def _check_connection(args) -> int:
    import asyncio

    from core.llm_adapter import LLMAdapter

    config = AppConfig(
        provider=args.provider,  # type: ignore[arg-type]
        api_key=args.key,
        model=args.model or DEFAULT_MODELS.get(args.provider, ""),
        base_url=args.base_url,
    )
    ok, message = asyncio.run(LLMAdapter(config).test_connection())
    print(("BAŞARILI: " if ok else "BAŞARISIZ: ") + message)
    return 0 if ok else 1


def _make_config(args):
    from core.user_dictionary import load_user_dictionary

    user_dict = None
    if not args.no_user_dict:
        user_dict = (
            load_user_dictionary(Path(args.user_dict).expanduser())
            if args.user_dict
            else load_user_dictionary()
        )

    config = AppConfig(
        provider=args.provider,  # type: ignore[arg-type]
        api_key=args.key,
        model=args.model or DEFAULT_MODELS.get(args.provider, ""),
        base_url=args.base_url,
        batch_size=args.batch_size,
        max_concurrency=args.concurrency,
        scan_mode=args.mode,  # type: ignore[arg-type]
    )
    level_idx = {"off": 0, "low": 1, "medium": 2, "high": 3}[args.second_pass]
    _label, level_radius, level_limit = SECOND_PASS_LEVELS[level_idx]
    second_radius = args.second_pass_radius or level_radius
    second_limit = level_limit if args.second_pass_limit < 0 else args.second_pass_limit

    options = JobOptions(
        scan_mode=args.mode,
        dry_run=args.dry_run,
        local_only=args.local_only,
        rebuild_chapters=not args.no_chapters,
        format_headings=not args.no_format_headings,
        heading_llm=args.heading_llm,
        fix_layout=not args.no_layout_fix,
        fix_links=not args.no_link_fix,
        max_chapter_level=args.max_level,
        output_path=Path(args.output).expanduser() if args.output else None,
        keep_workdir=args.keep_workdir,
        report_path=Path(args.report).expanduser() if args.report else None,
        write_output=not args.dry_run,
        user_dict=user_dict,
        ignore_user_dict=args.no_user_dict,
        write_report=not args.no_report,
        report_dir=Path(args.report_dir).expanduser() if args.report_dir else None,
        create_backup=not args.no_backup,
        second_pass=level_idx > 0,
        second_pass_radius=second_radius,
        second_pass_limit=second_limit,
        fix_metadata=not args.no_metadata,
        convert_to_epub3=args.convert_epub3,
    )
    return config, options, user_dict


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if not args.key:
        env_var = {
            "gemini": "GEMINI_API_KEY",
            "deepseek": "DEEPSEEK_API_KEY",
            "claude": "ANTHROPIC_API_KEY",
            "openai": "OPENAI_API_KEY",
        }.get(args.provider, "")
        args.key = os.environ.get(env_var, "") if env_var else ""

    if args.check:
        return _check_connection(args)

    if args.list_models:
        return _list_models(args)

    if args.download_corpus:
        from core.corpus_builder import download_turkish_frequency_corpus

        stats = download_turkish_frequency_corpus()
        print(
            f"Derlem indirildi: {stats.unique_words:,} geçerli Türkçe kelime → {stats.freq_path}"
        )
        return 0

    if args.build_corpus:
        from core.corpus_builder import build_corpus_from_path

        src = Path(args.build_corpus).expanduser()
        if not src.exists():
            print(f"Hata: Yol bulunamadı: {src}")
            return 2
        stats = build_corpus_from_path(src, progress=print)
        print(
            f"Derlem güncellendi ({stats.files_scanned} dosya): "
            f"{stats.unique_words:,} kelime, {stats.unique_bigrams:,} 2-gram."
        )
        return 0

    if args.undo:
        from core.backup import undo_last

        try:
            results = undo_last()
        except ValueError as exc:
            print(f"Uyarı: {exc}")
            return 1
        for item in results:
            print(f"{Path(item['output']).name}: {item['action']}")
        return 0

    if not args.epub:
        build_parser().print_help()
        return 2

    epub_path = Path(args.epub).expanduser()

    if (
        args.provider not in ("ollama", "custom")
        and not args.key
        and not args.dry_run
        and not args.local_only
    ):
        print(
            "Uyarı: API anahtarı yok. --key ile verin veya ortam değişkeni tanımlayın "
            "(GEMINI_API_KEY / DEEPSEEK_API_KEY / ANTHROPIC_API_KEY / OPENAI_API_KEY)."
        )
        print("İpucu: Sadece taramak için --dry-run kullanabilirsiniz (0 token).")
        return 2

    config, options, user_dict = _make_config(args)

    def progress(msg: str, elapsed: float) -> None:
        print(f"[{elapsed:6.1f}s] {msg}")

    from core.spell_detector import get_detector

    get_detector(ROOT / "assets" / "dictionaries" / "tr_TR")

    # Batch mode: input is a directory.
    if epub_path.is_dir():
        from core.batch import run_batch

        print(f"Toplu işlem: {epub_path}")
        batch = run_batch(epub_path, config, options, ROOT, on_progress=progress)
        print()
        print("=== TOPLU ÖZET ===")
        for item in batch.items:
            if item.error:
                print(f"  {item.source.name}: HATA - {item.error}")
            elif item.report is not None:
                r = item.report
                s = r.stats
                print(
                    f"  {item.source.name}: {s.suspect_count} şüpheli, "
                    f"{s.accepted_fixes} düzeltme, "
                    f"{s.llm_calls} çağrı, {s.tokens_in + s.tokens_out} token"
                    + (f" -> {r.output}" if r.output else "")
                )
        print(f"\nToplam: {batch.processed} kitap işlendi, {batch.failed} hata")
        return 0 if batch.failed == 0 else 1

    if not epub_path.exists():
        print(f"Uyarı: Dosya bulunamadı -> {epub_path}")
        return 2

    report = run_job(epub_path, config, options, ROOT, progress=progress)

    s = report.stats
    estimate = estimate_cost(s.suspect_count, s.unique_suspect_contexts, args.batch_size)
    print()
    print("=== ÖZET ===")
    print(f"Kelime: {s.total_words} | Şüpheli: {s.suspect_count} | Benzersiz bağlam: {s.unique_suspect_contexts}")
    if s.local_fixes:
        print(f"Yerel düzeltme: {s.local_fixes} (sözlük + OCR modeli, 0 token)")
    if user_dict is not None and not user_dict.is_empty():
        print(f"Kişisel sözlük: {user_dict.summary()}")
    print(
        f"Tahmini: {estimate['batches']} istek, "
        f"~{int(estimate['tokens_in']):,} giriş / ~{int(estimate['tokens_out']):,} çıkış token"
    )
    print(f"LLM çağrısı: {s.llm_calls} | Token (giriş/çıkış): {s.tokens_in}/{s.tokens_out}")
    print(f"Kabul: {s.accepted_fixes} | Önbellekten: {s.cached_hits} | Reddedilen: {s.rejected_fixes}")
    if s.chapter_count:
        print(f"Bölüm: {s.chapter_count}")
    if report.report_html:
        print(f"Rapor: {report.report_html}")
    if s.warnings:
        print("Uyarılar:")
        for w in s.warnings[:10]:
            print(f"  - {w}")
    print(f"Süre: {report.elapsed_seconds:.1f}s")
    if report.output:
        print(f"Çıktı: {report.output}")
    return 0 if not report.errors else 1


if __name__ == "__main__":
    sys.exit(main())
