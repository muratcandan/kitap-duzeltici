"""Verifies that local-only mode writes fixes without invoking an LLM."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import core.corrector as corrector
from core.models import AppConfig
from core.pipeline import JobOptions, run_job
from tests.make_sample_epub import build_sample_epub

ROOT = Path(__file__).resolve().parent.parent


async def _must_not_run(*_args, **_kwargs):
    raise AssertionError("local-only mode invoked an LLM")


def main() -> None:
    data = Path("/tmp/kitapduzeltici-local-only-test")
    shutil.rmtree(data, ignore_errors=True)
    data.mkdir(parents=True)
    source = data / "book.epub"
    output = data / "book_fixed.epub"
    build_sample_epub(source)

    original = corrector.LLMAdapter.complete
    corrector.LLMAdapter.complete = _must_not_run  # type: ignore[method-assign]
    try:
        report = run_job(
            source,
            AppConfig(provider="gemini", api_key=""),
            JobOptions(
                local_only=True,
                output_path=output,
                write_output=True,
                create_backup=False,
            ),
            ROOT,
        )
    finally:
        corrector.LLMAdapter.complete = original  # type: ignore[method-assign]

    assert report.stats.llm_calls == 0
    assert output.exists()
    assert report.stats.local_fixes > 0
    print(f"yerel mod: {report.stats.local_fixes} düzeltme, 0 LLM çağrısı ✅")
    shutil.rmtree(data, ignore_errors=True)


if __name__ == "__main__":
    main()
