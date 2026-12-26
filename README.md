# Fantasy NBA Bülteni

Akış: GitHub Actions (günde 2 kez) -> update.py -> site/data.json -> Netlify sitesi

## Kurulum
1. GitHub'da yeni bir repo aç, bu klasörün İÇİNDEKİLERİ yükle (.github klasörü dahil; gizli olduğu için gözden kaçabilir).
2. Actions sekmesi > "Bulteni guncelle" > Run workflow. İlk çalışma son 21 günün box score'larını çeker.
3. Netlify > Add new site > Import from Git > repoyu seç. Ayarlar netlify.toml'dan gelir.
4. Sitede "Kadrom" kutusuna oyuncularını yaz.

Push hatası alırsan: Settings > Actions > General > Workflow permissions > Read and write.

## Ayarlar
- Puanlama: update.py içindeki fantasy() (varsayılan ESPN puan ligi).
- Anomali eşikleri: anomalies(). Haber kaynakları: FEEDS.
