"""Üretilen dosyaların geçmişi ve tek tıkla geri alma.

Her işten önce, varsa eski çıktı `backups/` klasörüne kopyalanır; yeni çıktı,
raporlar ve kaynak bilgisi `output_history.json` dosyasına yazılır. "Geri al"
dendiğinde son iş (veya son toplu iş) eski hâline döner: yedek varsa geri
kopyalanır, yoksa yeni oluşturulan dosya silinir.

Kaynak EPUB'a hiçbir zaman dokunulmaz; geri alma yalnızca üretilen dosyalarla
ilgilidir.
"""
from __future__ import annotations

import json
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from core.paths import backups_dir, output_history_path

MANIFEST_LIMIT = 60


def _load() -> List[Dict[str, str]]:
    path = output_history_path()
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict) and item.get("output")]


def _save(records: List[Dict[str, str]]) -> None:
    path = output_history_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def backup_existing_output(output_path: Path) -> Optional[Path]:
    """Copies an existing output aside before it is overwritten."""
    if not output_path.exists():
        return None
    folder = backups_dir()
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = folder / f"{output_path.stem}-{stamp}-{uuid.uuid4().hex[:6]}{output_path.suffix}"
    shutil.copy2(output_path, target)
    return target


def record_output(
    *,
    source: Path,
    output: Path,
    backup: Optional[Path],
    title: str = "",
    batch_id: str = "",
    report_html: str = "",
    report_csv: str = "",
) -> None:
    records = _load()
    records.append(
        {
            "time": datetime.now().isoformat(timespec="seconds"),
            "source": str(source),
            "output": str(output),
            "backup": str(backup) if backup else "",
            "title": title,
            "batch_id": batch_id,
            "report_html": report_html,
            "report_csv": report_csv,
        }
    )
    _save(records[-MANIFEST_LIMIT:])


def last_record() -> Optional[Dict[str, str]]:
    records = _load()
    return records[-1] if records else None


def list_history() -> List[Dict[str, str]]:
    """Returns saved output records, newest first for UI display."""
    return list(reversed(_load()))


def undo_last() -> List[Dict[str, str]]:
    """Restores the most recent job (whole batch if it was one)."""
    records = _load()
    if not records:
        raise ValueError("Geri alınacak bir işlem yok.")

    batch_id = records[-1].get("batch_id", "")
    if batch_id:
        targets = [r for r in records if r.get("batch_id") == batch_id]
    else:
        targets = [records[-1]]

    results: List[Dict[str, str]] = []
    for record in targets:
        output = Path(record["output"])
        backup = Path(record["backup"]) if record.get("backup") else None
        action = "missing"
        if backup is not None and backup.exists():
            output.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(backup, output)
            backup.unlink(missing_ok=True)
            action = "restored"
        elif output.exists() and not record.get("backup"):
            # The file did not exist before the job, so undo removes it.
            output.unlink()
            action = "deleted"
        for key in ("report_html", "report_csv"):
            value = record.get(key, "")
            if value:
                Path(value).unlink(missing_ok=True)
        results.append({"output": str(output), "action": action})

    remaining = [r for r in records if not any(r is t for t in targets)]
    _save(remaining)
    return results
