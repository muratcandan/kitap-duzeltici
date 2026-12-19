from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import List, Literal, Optional


ProviderType = Literal["claude", "openai", "gemini", "ollama", "deepseek", "custom"]
ScanMode = Literal["economic", "deep"]

# Suspect reasons whose answer depends only on the word itself, never on the
# sentence. They can be deduplicated book-wide and cached by word.
WORD_LEVEL_REASONS = frozenset(
    {"not_in_dict", "ocr_pattern", "ocr_confusion", "ocr_confusion_auto", "user_dict"}
)

# Reasons that are already resolved locally, without any API call.
LOCAL_REASONS = frozenset({"ocr_confusion_auto", "user_dict"})


def is_word_level(reason: str) -> bool:
    return reason in WORD_LEVEL_REASONS


@dataclass
class AppConfig:
    provider: ProviderType = "claude"
    api_key: str = ""
    model: str = "claude-3-5-haiku-latest"
    # Ollama'da büyük modelin yalnızca bağlama duyarlı adaylarda kullanılmasını
    # sağlayan isteğe bağlı hızlı model. Boşsa otomatik profil davranışı korunur.
    fast_model: str = ""
    # JSON OCR cevapları için yeterli, gereksiz büyük bağlam penceresinden daha
    # hızlıdır. Kullanıcı profilleri bunu gerektiğinde yükseltebilir.
    ollama_num_ctx: int = 4096
    # Bulut sağlayıcılarda bağlamı göndermeden yalnızca kelime/adayı kontrolü.
    cloud_send_context: bool = True
    # 0 = sınırsız. Tahmini giriş+çıkış tokenı bu sınırı aşarsa istek başlamaz.
    cloud_token_limit: int = 0
    base_url: str = ""
    scan_mode: ScanMode = "economic"
    batch_size: int = 25
    max_concurrency: int = 4
    strip_page_numbers: bool = True
    fix_hyphenation: bool = True
    rebuild_chapters: bool = True
    use_llm_for_chapters: bool = True
    # Başlıkları algıla, kalınlaştır ve (bölümleme açıksa) ayrı dosyalara böl.
    format_headings: bool = True
    # Yerel kuralların çözemediği başlık kelimelerini modele sor.
    heading_llm: bool = True
    # Görsel/CSS/manifest ve taşma sorunlarını onar; düzeni koru.
    fix_layout: bool = True
    # Bozuk dipnot/endnote bağlantılarını onar ve geri dönüş bağlantısı ekle.
    fix_links: bool = True
    # Türkçe tipografi temizliği (noktalama boşlukları, dengeli akıllı tırnak, üç nokta, konuşma çizgisi).
    fix_typography: bool = False
    # Sayfa sonunda cümle bitmeden bölünen OCR paragraflarını güvenle birleştir.
    merge_broken_paragraphs: bool = False
    # Görünüm: "system" | "light" | "dark"
    theme: str = "system"
    # Arayüz temel yazı ölçeği.
    font_scale: float = 1.0


def effective_concurrency(config: AppConfig) -> int:
    """Choose safe local-model concurrency without changing correction rules."""
    configured = max(1, int(config.max_concurrency))
    if config.provider != "ollama":
        return configured

    cores = os.cpu_count() or 1
    model = (config.model or "").lower()
    large_markers = ("7b", "8b", "9b", "13b", "14b", "32b", "34b", "70b", "72b")
    if cores <= 4 or any(marker in model for marker in large_markers):
        return 1
    return min(configured, 2)


@dataclass
class SuspectItem:
    id: int
    file_href: str
    block_index: int
    word_index_in_block: int
    char_start: int
    char_end: int
    original_word: str
    context_snippet: str
    reason: str = "not_in_dict"
    # Filled by the OCR confusion model: a locally decided fix (zero tokens)
    # or a ranked shortlist the model may use as a hint.
    suggested_fix: Optional[str] = None
    candidates: List[str] = field(default_factory=list)


@dataclass
class FixProposal:
    suspect_id: int
    file_href: str
    block_index: int
    char_start: int
    char_end: int
    original_word: str
    fixed_word: str
    context_snippet: str
    status: Literal["accepted", "rejected", "cached", "unchanged", "auto"]
    note: str = ""
    # Sıralama ve raporlamada önerinin hangi denetim türünden geldiğini
    # ayırt etmek için korunur. Eski kayıtlar için boş bırakılabilir.
    reason: str = ""

    @property
    def confidence(self) -> float:
        """Conservative, explainable confidence used by the review filter."""
        return {
            "auto": 0.97,
            "cached": 0.88,
            "accepted": 0.70,
            "rejected": 0.18,
            "unchanged": 1.0,
        }.get(self.status, 0.50)


@dataclass
class ChapterCandidate:
    id: int
    file_href: str
    element_index: int
    title: str
    tag_name: str
    level: int = 1
    preview_text: str = ""
    selected: bool = True
    top_index: int = -1
    word_count: int = 0
    # True for real chapters (BÖLÜM/CHAPTER/h1), False for section headings.
    # Sections are detected and made bold, but are not split into separate
    # spine files unless the user explicitly selects them.
    is_chapter: bool = True
    # Original block positions used by format_headings(). -1 = not present.
    marker_index: int = -1
    number_index: int = -1
    title_index: int = -1
    title_end_index: int = -1
    score: float = 0.0


@dataclass
class JobStats:
    total_words: int = 0
    unique_words: int = 0
    suspect_count: int = 0
    unique_suspect_contexts: int = 0
    cached_hits: int = 0
    checkpoint_hits: int = 0
    llm_calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    ollama_load_ms: int = 0
    ollama_prompt_ms: int = 0
    ollama_eval_ms: int = 0
    accepted_fixes: int = 0
    rejected_fixes: int = 0
    local_fixes: int = 0
    chapter_count: int = 0
    heading_count: int = 0
    layout_fixes: int = 0
    warnings: list[str] = field(default_factory=list)


class JobCancelled(Exception):
    """Kullanıcı çalışan bir işlemi durdurduğunda fırlatılır."""
