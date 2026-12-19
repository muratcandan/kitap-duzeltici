"""Runs every offline test in one go."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = [
    "tests/run_local_pipeline.py",
    "tests/run_local_only_test.py",
    "tests/run_e2e_mock.py",
    "tests/run_chapter_test.py",
    "tests/run_heading_layout_test.py",
    "tests/run_heading_fix_test.py",
    "tests/run_heading_llm_test.py",
    "tests/run_model_list_test.py",
    "tests/run_ocr_confusion_test.py",
    "tests/run_preview_test.py",
    "tests/run_links_review_test.py",
    "tests/run_user_dict_test.py",
    "tests/run_batch_test.py",
    "tests/run_report_undo_test.py",
    "tests/run_second_pass_test.py",
    "tests/run_blacklist_test.py",
    "tests/run_metadata_test.py",
    "tests/run_cancel_test.py",
    "tests/run_config_store_test.py",
    "tests/run_local_enhancements_test.py",
    "tests/run_context_local_test.py",
    "tests/run_resume_test.py",
]


def main() -> int:
    failed = []
    with tempfile.TemporaryDirectory(prefix="kitapduzeltici-tests-") as data_dir:
        env = os.environ.copy()
        # Tests must never read or write the user's real config, dictionary,
        # backup history, or output manifest.
        env["EPUB_FIXER_DATA_DIR"] = data_dir
        for test in TESTS:
            print(f"\n===== {test} =====")
            result = subprocess.run([sys.executable, test], cwd=ROOT, env=env)
            if result.returncode != 0:
                failed.append(test)
    print()
    if failed:
        print("BAŞARISIZ:", ", ".join(failed))
        return 1
    print("TÜM TESTLER GEÇTİ ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
