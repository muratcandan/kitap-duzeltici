"""Builds large Turkish frequency and bigram corpora for zero-LLM OCR repair.

Supports two sources:
1. Local clean ``.epub`` / ``.txt`` book folders (extracts both word frequencies
   and adjacent 2-gram collocations, filtered through the Turkish Hunspell
   dictionary so OCR typos never pollute the corpus).
2. Public open frequency lists (such as HermitDave FrequencyWords ``tr_50k.txt``)
   downloaded via HTTPS and filtered through the Turkish Hunspell dictionary.
"""
from __future__ import annotations

import shutil
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Tuple

import httpx

from core.epub_io import parse_xhtml, unpack_epub
from core.spell_detector import (
    TurkishSpellDetector,
    get_detector,
    iter_text_blocks,
    iter_word_matches,
    tr_lower,
)
from core.tr_context import reload_external_bigrams
from core.tr_frequency import reload_external_freq

DEFAULT_FREQ_URL = (
    "https://raw.githubusercontent.com/hermitdave/FrequencyWords/master/"
    "content/2018/tr/tr_50k.txt"
)


@dataclass
class CorpusStats:
    files_scanned: int = 0
    unique_words: int = 0
    unique_bigrams: int = 0
    freq_path: str = ""
    bigrams_path: str = ""


def _default_dict_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "assets" / "dictionaries"


def _load_existing_tsv(path: Path) -> Counter[str]:
    counts: Counter[str] = Counter()
    if not path.exists():
        return counts
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        parts = line.strip().split("\t")
        if len(parts) >= 2:
            try:
                counts[tr_lower(parts[0])] += int(parts[1])
            except ValueError:
                continue
    return counts


def _load_existing_bigrams(path: Path) -> Counter[Tuple[str, str]]:
    counts: Counter[Tuple[str, str]] = Counter()
    if not path.exists():
        return counts
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        parts = line.strip().split("\t")
        if len(parts) >= 3:
            try:
                counts[(tr_lower(parts[0]), tr_lower(parts[1]))] += int(parts[2])
            except ValueError:
                continue
    return counts


def _ingest_text(
    text: str,
    detector: TurkishSpellDetector,
    words: Counter[str],
    bigrams: Counter[Tuple[str, str]],
) -> None:
    prev = ""
    for m in iter_word_matches(text):
        tok = m.group(0)
        if not tok.isalpha() or len(tok) < 2:
            prev = ""
            continue
        lw = tr_lower(tok)
        if not detector.is_valid_word(lw):
            prev = ""
            continue
        words[lw] += 1
        if prev:
            bigrams[(prev, lw)] += 1
        prev = lw


def build_corpus_from_path(
    source: Path,
    out_dir: Optional[Path] = None,
    *,
    min_word_freq: int = 2,
    min_bigram_freq: int = 2,
    merge_existing: bool = True,
    progress: Optional[Callable[[str], None]] = None,
) -> CorpusStats:
    """Indexes clean ``.epub`` and ``.txt`` files into ``tr_freq.tsv`` and ``tr_bigrams.tsv``."""
    target_dir = out_dir or _default_dict_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    freq_path = target_dir / "tr_freq.tsv"
    bigrams_path = target_dir / "tr_bigrams.tsv"

    detector = get_detector(_default_dict_dir() / "tr_TR")
    words = _load_existing_tsv(freq_path) if merge_existing else Counter()
    bigrams = _load_existing_bigrams(bigrams_path) if merge_existing else Counter()

    files = (
        [source]
        if source.is_file()
        else sorted(
            p
            for p in source.rglob("*")
            if p.is_file() and p.suffix.lower() in (".epub", ".txt")
        )
    )
    scanned = 0
    for fpath in files:
        if fpath.name.endswith("_fixed.epub"):
            continue
        if progress:
            progress(f"Derlem taranıyor: {fpath.name}")
        if fpath.suffix.lower() == ".txt":
            _ingest_text(
                fpath.read_text(encoding="utf-8", errors="ignore"),
                detector,
                words,
                bigrams,
            )
            scanned += 1
        elif fpath.suffix.lower() == ".epub":
            tmp = Path(tempfile.mkdtemp(prefix="corpus_epub_"))
            try:
                book = unpack_epub(fpath, tmp)
                for href in book.spine_hrefs():
                    xhtml = book.resolve_href(href)
                    if not xhtml.exists():
                        continue
                    tree = parse_xhtml(xhtml)
                    for _idx, _el, text in iter_text_blocks(tree.getroot()):
                        _ingest_text(text, detector, words, bigrams)
                scanned += 1
            except Exception:  # noqa: BLE001
                pass
            finally:
                shutil.rmtree(tmp, ignore_errors=True)

    kept_words = [(w, c) for w, c in words.most_common() if c >= min_word_freq]
    kept_bigrams = [
        (w1, w2, c) for (w1, w2), c in bigrams.most_common() if c >= min_bigram_freq
    ]

    freq_path.write_text(
        "\n".join(f"{w}\t{c}" for w, c in kept_words) + ("\n" if kept_words else ""),
        encoding="utf-8",
    )
    bigrams_path.write_text(
        "\n".join(f"{w1}\t{w2}\t{c}" for w1, w2, c in kept_bigrams)
        + ("\n" if kept_bigrams else ""),
        encoding="utf-8",
    )
    reload_external_freq()
    reload_external_bigrams()
    return CorpusStats(
        files_scanned=scanned,
        unique_words=len(kept_words),
        unique_bigrams=len(kept_bigrams),
        freq_path=str(freq_path),
        bigrams_path=str(bigrams_path),
    )


def download_turkish_frequency_corpus(
    url: str = DEFAULT_FREQ_URL,
    out_dir: Optional[Path] = None,
) -> CorpusStats:
    """Downloads a public Turkish frequency list and filters it via tr_TR Hunspell."""
    target_dir = out_dir or _default_dict_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    freq_path = target_dir / "tr_freq.tsv"

    resp = httpx.get(url, timeout=30.0, follow_redirects=True)
    resp.raise_for_status()

    detector = get_detector(_default_dict_dir() / "tr_TR")
    words: Counter[str] = _load_existing_tsv(freq_path)
    for line in resp.text.splitlines():
        parts = line.strip().split()
        if len(parts) < 2:
            continue
        tok = tr_lower(parts[0].strip())
        if not tok.isalpha() or len(tok) < 2:
            continue
        try:
            cnt = int(parts[1])
        except ValueError:
            continue
        if cnt > 0 and detector.is_valid_word(tok):
            if cnt > words[tok]:
                words[tok] = cnt

    kept = words.most_common()
    freq_path.write_text(
        "\n".join(f"{w}\t{c}" for w, c in kept) + ("\n" if kept else ""),
        encoding="utf-8",
    )
    reload_external_freq()
    return CorpusStats(
        files_scanned=1,
        unique_words=len(kept),
        unique_bigrams=0,
        freq_path=str(freq_path),
    )
