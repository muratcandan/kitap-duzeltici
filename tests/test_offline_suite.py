"""Pytest wrapper that runs all standalone offline test scripts in-process.

Running in-process shares the cached Turkish Hunspell dictionary across tests,
making the full suite much faster than spawning 17 separate subprocesses.
"""
from __future__ import annotations

import asyncio
import importlib
import inspect
import os
from pathlib import Path

import pytest

from core.llm_adapter import LLMAdapter

STANDALONE_MODULES = [
    "tests.run_local_pipeline",
    "tests.run_local_only_test",
    "tests.run_e2e_mock",
    "tests.run_chapter_test",
    "tests.run_heading_layout_test",
    "tests.run_heading_fix_test",
    "tests.run_heading_llm_test",
    "tests.run_model_list_test",
    "tests.run_ocr_confusion_test",
    "tests.run_preview_test",
    "tests.run_links_review_test",
    "tests.run_user_dict_test",
    "tests.run_batch_test",
    "tests.run_report_undo_test",
    "tests.run_second_pass_test",
    "tests.run_blacklist_test",
    "tests.run_metadata_test",
    "tests.run_cancel_test",
    "tests.run_config_store_test",
    "tests.run_local_enhancements_test",
    "tests.run_context_local_test",
]


@pytest.mark.parametrize("module_name", STANDALONE_MODULES)
def test_standalone_script(module_name: str, tmp_path: Path) -> None:
    orig_complete = LLMAdapter.complete
    prev_data_dir = os.environ.get("EPUB_FIXER_DATA_DIR")
    os.environ["EPUB_FIXER_DATA_DIR"] = str(tmp_path)
    try:
        mod = importlib.import_module(module_name)
        main_fn = getattr(mod, "main")
        if inspect.iscoroutinefunction(main_fn):
            asyncio.run(main_fn())
        else:
            result = main_fn()
            if isinstance(result, int):
                assert result == 0
    finally:
        LLMAdapter.complete = orig_complete  # type: ignore[method-assign]
        if prev_data_dir is None:
            os.environ.pop("EPUB_FIXER_DATA_DIR", None)
        else:
            os.environ["EPUB_FIXER_DATA_DIR"] = prev_data_dir
