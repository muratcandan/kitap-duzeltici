"""İnsan tarafından okunabilir iş raporu (HTML + CSV).

Kitabın yanına `<ad>.rapor.html` ve `<ad>.rapor.csv` yazılır: hangi kelime
neye dönüştü, kaçı yerel/önbellek/modelden geldi, ne kadarı güvenlik
kontrolünde elendi. CSV, Excel ve Google Sheets'te doğrudan açılır.
"""
from __future__ import annotations

import csv
import html
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from core.models import FixProposal

STATUS_LABELS: Dict[str, str] = {
    "auto": "yerel (0 token)",
    "cached": "önbellek",
    "accepted": "model",
    "rejected": "elendi (güvenlik)",
    "unchanged": "değişmedi",
}


def _label(proposal: FixProposal) -> str:
    if proposal.note == "kişisel sözlük":
        return "kişisel sözlük"
    return STATUS_LABELS.get(proposal.status, proposal.status)


def estimate_token_cost_usd(tokens_in: int, tokens_out: int) -> float:
    """Rough Flash-tier reference cost ($0.10 / 1M input, $0.40 / 1M output)."""
    return (max(0, tokens_in) * 0.10 + max(0, tokens_out) * 0.40) / 1_000_000.0


def report_base_path(output_path: Path, report_dir: Optional[Path] = None) -> Path:
    folder = report_dir or output_path.parent
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{output_path.stem}.rapor"


def write_csv(report, base: Path) -> Path:
    path = base.with_suffix(".csv")
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle, delimiter=";")
        writer.writerow(["durum", "önce", "sonra", "kaynak", "not", "dosya"])
        for p in report.proposals_detail:
            if p.status == "unchanged":
                continue
            writer.writerow(
                [
                    p.status,
                    p.original_word,
                    p.fixed_word,
                    _label(p),
                    p.note,
                    p.file_href,
                ]
            )
    return path


def write_html(report, base: Path) -> Path:
    path = base.with_suffix(".html")
    stats = report.stats
    rows: List[str] = []
    for p in report.proposals_detail:
        if p.status == "unchanged":
            continue
        css = ' class="muted"' if p.status == "rejected" else ""
        rows.append(
            "<tr{css}><td>{before}</td><td>{after}</td><td>{source}</td>"
            "<td>{file}</td></tr>".format(
                css=css,
                before=html.escape(p.original_word),
                after=html.escape(p.fixed_word),
                source=html.escape(_label(p)),
                file=html.escape(p.file_href),
            )
        )
    if not rows:
        rows.append('<tr><td colspan="4" class="muted">Düzeltme bulunmadı.</td></tr>')

    warnings = "".join(
        f"<li>{html.escape(w)}</li>" for w in (stats.warnings + report.errors)
    )
    warnings_block = f"<h2>Uyarılar</h2><ul>{warnings}</ul>" if warnings else ""

    title = html.escape(report.title or Path(report.source).stem or "Kitap")
    applied = report.applied_fixes or stats.accepted_fixes
    heading_fix = report.heading_fixes or {}
    heading_words_fixed = int(heading_fix.get("words_fixed") or 0)
    heading_llm = report.heading_llm or {}
    heading_llm_words = int(heading_llm.get("words_fixed") or 0)
    link_fix = report.link_fixes or {}
    links_repaired = int(link_fix.get("links_repaired") or 0)
    backlinks_added = int(link_fix.get("backlinks_added") or 0)
    total_tokens = stats.tokens_in + stats.tokens_out
    est_cost = estimate_token_cost_usd(stats.tokens_in, stats.tokens_out)
    cost_card = (
        f'<div class="card"><b>~${est_cost:.4f}</b>'
        f'<span>tahmini API maliyeti</span></div>'
        if total_tokens > 0
        else '<div class="card"><b>$0</b><span>tahmini API maliyeti</span></div>'
    )
    document = f"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} — düzeltme raporu</title>
<style>
  :root {{ color-scheme: light dark; }}
  body {{ font-family: -apple-system, "Segoe UI", Roboto, sans-serif; margin: 0 auto;
         max-width: 980px; padding: 32px 20px 60px; line-height: 1.55;
         background: #f7f9fc; color: #1c2430; }}
  h1 {{ font-size: 24px; margin-bottom: 4px; }}
  h2 {{ font-size: 16px; margin-top: 28px; }}
  .sub {{ color: #5d6b7f; margin-top: 0; }}
  .cards {{ display: flex; flex-wrap: wrap; gap: 12px; margin: 20px 0 8px; }}
  .card {{ background: #fff; border: 1px solid #e2e7ef; border-radius: 12px;
           padding: 12px 16px; min-width: 130px; }}
  .card b {{ display: block; font-size: 22px; }}
  .card span {{ color: #5d6b7f; font-size: 13px; }}
  table {{ width: 100%; border-collapse: collapse; background: #fff;
           border: 1px solid #e2e7ef; border-radius: 12px; overflow: hidden; }}
  th, td {{ text-align: left; padding: 8px 12px; border-bottom: 1px solid #edf1f6;
            font-size: 14px; }}
  th {{ background: #f0f4fa; font-weight: 600; }}
  tr:last-child td {{ border-bottom: none; }}
  .muted {{ color: #98a3b3; }}
  code {{ background: #eef2f8; padding: 1px 5px; border-radius: 4px; }}
  @media (prefers-color-scheme: dark) {{
    body {{ background: #171b22; color: #e4e9f1; }}
    .card, table {{ background: #1d222b; border-color: #2a313d; }}
    th {{ background: #232a35; }}
    td {{ border-color: #262d38; }}
    .sub, .muted {{ color: #8b97a8; }}
    code {{ background: #262d38; }}
  }}
</style>
</head>
<body>
<h1>{title}</h1>
<p class="sub">{html.escape(Path(report.source).name)} → {html.escape(Path(report.output).name if report.output else "—")}</p>

<div class="cards">
  <div class="card"><b>{applied:,}</b><span>kitaba yazılan düzeltme</span></div>
  <div class="card"><b>{stats.local_fixes:,}</b><span>yerel (0 token)</span></div>
  <div class="card"><b>{stats.cached_hits:,}</b><span>önbellekten</span></div>
  <div class="card"><b>{stats.rejected_fixes:,}</b><span>güvenlikte elendi</span></div>
  <div class="card"><b>{stats.llm_calls:,}</b><span>model çağrısı</span></div>
  <div class="card"><b>{total_tokens:,}</b><span>token ({stats.tokens_in:,} giriş / {stats.tokens_out:,} çıkış)</span></div>
  {cost_card}
  <div class="card"><b>{stats.heading_count:,}</b><span>düzenlenen başlık</span></div>
  <div class="card"><b>{heading_words_fixed:,}</b><span>başlıkta yerel düzeltme</span></div>
  <div class="card"><b>{heading_llm_words:,}</b><span>başlıkta model düzeltmesi</span></div>
  <div class="card"><b>{links_repaired:,}</b><span>onarılan bağlantı</span></div>
  <div class="card"><b>{backlinks_added:,}</b><span>dipnot dönüş bağlantısı</span></div>
  <div class="card"><b>{stats.layout_fixes:,}</b><span>düzen onarımı</span></div>
</div>

<h2>Düzeltmeler</h2>
<table>
<thead><tr><th>Önce</th><th>Sonra</th><th>Kaynak</th><th>Dosya</th></tr></thead>
<tbody>
{''.join(rows)}
</tbody>
</table>

{warnings_block}
<p class="sub">Süre: {report.elapsed_seconds:.1f} s · {stats.chapter_count} Kindle bölümü ·
{stats.total_words:,} kelime tarandı</p>
</body>
</html>
"""
    path.write_text(document, encoding="utf-8")
    return path


def write_reports(
    report, output_path: Path, report_dir: Optional[Path] = None
) -> Tuple[str, str]:
    """Writes both files and returns their paths (HTML, CSV)."""
    base = report_base_path(output_path, report_dir)
    html_path = write_html(report, base)
    csv_path = write_csv(report, base)
    return str(html_path), str(csv_path)
