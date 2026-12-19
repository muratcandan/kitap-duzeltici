from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
)

GUIDE_HTML = """
<h2>Ollama ile yerel (ücretsiz) model kullanma rehberi</h2>

<p>Ollama, büyük dil modellerini kendi bilgisayarınızda çalıştıran ücretsiz bir
araçtır. İnternet bağlantısı ve API anahtarı gerekmez; tüm işlem yerelde
yapılır.</p>

<h3>1. Kurulum</h3>
<ul>
  <li><b>macOS:</b> <code>brew install ollama</code> veya
      <a href="https://ollama.com/download">ollama.com/download</a> adresinden .dmg.</li>
  <li><b>Windows:</b> <a href="https://ollama.com/download">ollama.com/download</a>
      adresinden kurulum dosyası.</li>
  <li><b>Linux:</b> <code>curl -fsSL https://ollama.com/install.sh | sh</code></li>
</ul>

<h3>2. Sunucuyu başlatma</h3>
<p>Terminalde <code>ollama serve</code> komutunu çalıştırın (arka planda kalır).
Uygulamadaki <b>Ollama sihirbazı</b> bu adımı tek tıkla yapabilir.</p>

<h3>3. Model indirme</h3>
<p>Terminalde <code>ollama pull &lt;model&gt;</code>. Önerilen modeller:</p>
<table border="1" cellpadding="4" cellspacing="0">
  <tr><th>Model</th><th>Boyut</th><th>Not</th></tr>
  <tr><td>qwen2.5:7b</td><td>~4.7 GB</td><td>Türkçe için iyi, orta hız</td></tr>
  <tr><td>llama3.2:3b</td><td>~2.0 GB</td><td>Hızlı ve hafif</td></tr>
  <tr><td>qwen2.5:14b</td><td>~9 GB</td><td>Daha isabetli, yavaş</td></tr>
  <tr><td>qwen3.5:9b</td><td>~7.6 GB</td><td>Türkçe için iyi; düşünme modu otomatik kapatılır</td></tr>
</table>
<p>İndirme bir kez yapılır; model diske kaydedilir.</p>

<h3>4. Uygulamada kullanım</h3>
<ol>
  <li><b>Ayarlar</b> → sağlayıcı olarak <b>ollama</b> seçin.</li>
  <li>Adres: <code>http://localhost:11434</code> (varsayılan).</li>
  <li>Model alanını boş bırakın (otomatik) veya indirdiğiniz modelin adını yazın.</li>
  <li>Alternatif: <b>Ollama sihirbazı</b> düğmesi tüm adımları otomatik yapar.</li>
</ol>
<p><b>Düşünme (thinking) modu:</b> Uygulama Ollama'nın yerel
<code>/api/chat</code> uç noktasını <code>think: false</code> ile çağırır.
Böylece qwen3 gibi düşünme modelleri bile uzun "düşünme" yazmadan doğrudan
yanıt verir (istek başına ~5-10 saniye).</p>

<h3>5. Sorun giderme</h3>
<ul>
  <li><b>"Sunucu erişilemiyor":</b> <code>ollama serve</code> çalıştığından ve
      port 11434'ün açık olduğundan emin olun.</li>
  <li><b>"Model bulunamadı":</b> <code>ollama list</code> ile yüklü modelleri
      kontrol edin; gerekirse <code>ollama pull</code> ile indirin.</li>
  <li><b>Yavaşlık:</b> Düşünme modu uygulama tarafından otomatik kapatılır.
      Buna rağmen yavaşsa daha küçük model seçin (llama3.2:3b,
      qwen3.5:4b) veya GPU hızlandırmayı etkinleştirin.</li>
  <li><b>İlk tarama uzun:</b> Hunspell sözlüğü arka planda yüklenir; ilk
      tarama birkaç saniye daha sürer.</li>
</ul>

<h3>6. Notlar</h3>
<ul>
  <li>Yerel model tamamen ücretsizdir ve çevrimdışı çalışır.</li>
  <li>İlk çalıştırmada model RAM'e yüklenir; sonraki çağrılar hızlıdır.</li>
  <li>Kalite, model boyutuna bağlıdır; büyük modeller daha isabetlidir ama
      daha yavaştır.</li>
</ul>
"""


class OllamaGuideDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Ollama rehberi")
        self.resize(620, 560)
        layout = QVBoxLayout()
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        title = QLabel("Ollama yerel model rehberi")
        title.setObjectName("title")
        layout.addWidget(title)

        browser = QTextBrowser()
        browser.setOpenExternalLinks(True)
        browser.setHtml(GUIDE_HTML)
        layout.addWidget(browser, 1)

        btn = QPushButton("Kapat")
        btn.clicked.connect(self.accept)
        layout.addWidget(btn)

        self.setLayout(layout)
