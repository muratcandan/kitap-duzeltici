"""Builds a small valid EPUB used to verify the local pipeline (no API calls)."""
from __future__ import annotations

import sys
import zipfile
from pathlib import Path

CHAPTER1 = """<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml">
<head><title>Birinci Bölüm</title></head>
<body>
  <h1>BİRİNCİ BÖLÜM</h1>
  <p>Öğrenci kıtabı masaya bıraktı ve pencereden dışarı baktı.</p>
  <p>Sabah erkenden kalkan <i>Mehmet</i>, kahvaltıdan sonra
  gel-
miyor diye söylendi.</p>
  <p>Uzun bir yolculuğun ardından köye va-
  rıyoruz.</p>
  <p>142</p>
  <p>Kadın kan bağışı kampanyasına katıldı ve kam alanında gönüllü oldu.</p>
  <p>Bir başka satırda ise şöyle yazıyordu: geIiyor gibi görünse de aslında gelmiyordu.</p>
  <p>Ayrıca mesele ayrıntılı biçimde anlatıldı ve kimse itiraz etmedi.</p>
  <p>Raskolnikov koridorda durdu, Raskolnikov'un gözleri doldu. Raskolnikov sustu.</p>
</body>
</html>
"""

CHAPTER2 = """<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml">
<head><title>İkinci Bölüm</title></head>
<body>
  <h1>İKİNCİ BÖLÜM</h1>
  <p>Bu bölümde kıtabı yeniden okumaya karar verdi.</p>
  <p>Yeni bir kıta<span class="x">bı</span> aldı ve <i>kıtabı</i> okumaya başladı.</p>
  <p>“Yarın sabah erken kalkacağım,” dedi ve uyudu.</p>
</body>
</html>
"""

CONTAINER = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>
"""

OPF = """<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:uuid:test-book-0001</dc:identifier>
    <dc:title>Test Kitabı</dc:title>
    <dc:creator>Test Yazar</dc:creator>
    <dc:language>tr</dc:language>
  </metadata>
  <manifest>
    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
    <item id="ch1" href="chapter1.xhtml" media-type="application/xhtml+xml"/>
    <item id="ch2" href="chapter2.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine toc="ncx">
    <itemref idref="ch1"/>
    <itemref idref="ch2"/>
  </spine>
</package>
"""

NAV = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">
<head><title>İçindekiler</title></head>
<body>
  <nav epub:type="toc" id="toc">
    <h1>İçindekiler</h1>
    <ol>
      <li><a href="chapter1.xhtml">Birinci Bölüm</a></li>
      <li><a href="chapter2.xhtml">İkinci Bölüm</a></li>
    </ol>
  </nav>
</body>
</html>
"""

NCX = """<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
  <head>
    <meta name="dtb:uid" content="urn:uuid:test-book-0001"/>
    <meta name="dtb:depth" content="1"/>
  </head>
  <docTitle><text>Test Kitabı</text></docTitle>
  <navMap>
    <navPoint id="np1" playOrder="1">
      <navLabel><text>Birinci Bölüm</text></navLabel>
      <content src="chapter1.xhtml"/>
    </navPoint>
    <navPoint id="np2" playOrder="2">
      <navLabel><text>İkinci Bölüm</text></navLabel>
      <content src="chapter2.xhtml"/>
    </navPoint>
  </navMap>
</ncx>
"""


def build_sample_epub(output_path: Path) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output_path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", CONTAINER, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/content.opf", OPF, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/nav.xhtml", NAV, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/toc.ncx", NCX, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/chapter1.xhtml", CHAPTER1, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/chapter2.xhtml", CHAPTER2, compress_type=zipfile.ZIP_DEFLATED)
    return output_path


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("samples/sample_book.epub")
    print(f"Oluşturuldu: {build_sample_epub(target)}")
