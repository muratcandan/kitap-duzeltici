"""Performance smoke test: builds a ~90k word book and measures local scan time."""
from __future__ import annotations

import random
import shutil
import sys
import time
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

ROOT = Path(__file__).resolve().parent.parent

SENTENCES = [
    "Sabah erkenden kalkan çocuk, pencereden dışarı baktı ve gülümsedi.",
    "Uzun bir yolculuğun ardından köye vardıklarında hava kararmıştı.",
    "Öğretmen tahtaya yeni bir cümle yazdı ve sınıfa döndü.",
    "Kadın, elindeki kitabı masaya bıraktı ve çayını yudumladı.",
    "Şehrin gürültüsünden uzaklaşmak için her yaz bu köye gelirdi.",
    "Arkadaşlarıyla buluştuğu kafede saatlerce konuştu.",
    "Rüzgâr ağaçların yapraklarını savururken kimse konuşmuyordu.",
    "Yeni bir iş bulmak için şehir merkezine taşınmaya karar verdi.",
    "Kütüphanede aradığı kitabı bulamayınca eve geri döndü.",
    "Akşam yemeğinden sonra hep birlikte bahçeye çıktılar.",
]

ERRORS = [
    ("kitabı", "kıtabı"),
    ("geliyor", "geIiyor"),
    ("karar", "kanar"),
    ("sabah", "sabab"),
    ("pencereden", "pencereden"),
]


def _sentence(rng: random.Random) -> str:
    s = rng.choice(SENTENCES)
    if rng.random() < 0.04:
        good, bad = rng.choice(ERRORS)
        s = s.replace(good, bad, 1)
    return s


def build(path: Path, paragraphs: int = 300, sentences_per_para: int = 30) -> Path:
    rng = random.Random(7)
    body_parts: list[str] = []
    for i in range(paragraphs):
        if i % 25 == 0:
            body_parts.append(f"<h1>{'BÖLÜM'} {i // 25 + 1}</h1>")
        text = " ".join(_sentence(rng) for _ in range(sentences_per_para))
        body_parts.append(f"<p>{text}</p>")

    doc = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Bench</title></head>'
        "<body>\n" + "\n".join(body_parts) + "\n</body></html>\n"
    )
    opf = f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:uuid:bench</dc:identifier>
    <dc:title>Bench</dc:title><dc:creator>Bench</dc:creator><dc:language>tr</dc:language>
  </metadata>
  <manifest><item id="book" href="book.xhtml" media-type="application/xhtml+xml"/></manifest>
  <spine><itemref idref="book"/></spine>
</package>
"""
    container = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>
"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", container)
        zf.writestr("OEBPS/content.opf", opf)
        zf.writestr("OEBPS/book.xhtml", doc)
    return path
