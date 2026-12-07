# Stok Takip Sistemi

İplik ve tuhafiye dükkânı için barkodlu POS ve stok takip sistemi. Dükkânda yerel olarak çalışır, WooCommerce sitesiyle iki yönlü stok senkronu yapar.

![Hızlı satış ekranı](docs/pos.png)

## Neden yazıldı

Yaklaşık 40 çeşit iplik ve her birinin 40'a yakın rengiyle 1500'ü aşkın ürünü olan bir aile dükkânı için yazıldı. Bu ölçekte stok elle takip edilemiyor. Stok takip edilemeyince de dükkânı internete açmak, yani bir e-ticaret sitesi kurmak mümkün olmuyor. Bu proje ikisini birden çözmeyi hedefliyor: kasada barkodla hızlı satış ve sitenin stoğunu dükkânla otomatik olarak eşitlemek.

| Ürün yönetimi | Raporlar |
|---|---|
| ![Ürün yönetimi](docs/products.png) | ![Raporlar](docs/reports.png) |

**Teknolojiler:** Python, FastAPI, SQLAlchemy, SQLite (WAL), APScheduler, httpx, pytest · Arayüz: tek dosya HTML, Tailwind, Chart.js

## Sürüm geçmişi: v1 → v2

İlk commit projenin ilk halidir (v1). İkinci commit aşağıdaki değişiklikleri içerir.

| | v1 | v2 |
|---|---|---|
| Site bağlantısı | Yoktu: `sync_to_cloud()` kayıtları sadece "gönderildi" diye işaretliyordu | İki yönlü WooCommerce senkronu |
| Senkron aralığı | 1 saat | 60 sn (ayarlanabilir), toplu istek |
| Site siparişleri | Dükkân stoğundan düşmüyordu | Düşüyor; iptal ve iadede geri ekleniyor |
| Güvenlik | Veritabanı ve kaynak kod `/static/` altından indirilebiliyordu, giriş yoktu | Klasör artık dışarı açık değil, tüm sayfalar şifreli |
| Saatler | UTC tutulup yerel saat gibi gösteriliyordu (3 saat kayma) | Raporlar ve arayüz Türkiye saatinde |

## Kurulum

```bash
pip install -r requirements.txt
uvicorn main:app --port 8000
```

Denemek için hayali ürünler ve 30 günlük satışlarla demo verisi oluşturulabilir:

```bash
python seed_demo.py
```

İlk çalıştırmada rastgele bir POS şifresi oluşturulur. Şifre konsola yazılır ve `.env` dosyasına kaydedilir. Tarayıcıda `http://localhost:8000` adresini açınca bu kullanıcı adı ve şifre sorulur.

Eski `stock_tracker.db` dosyası aynı klasördeyse, ilk açılışta yeni şemaya otomatik taşınır. Veri kaybı olmaz.

Dükkândaki tablet gibi başka cihazlardan erişmek için `--host 0.0.0.0` eklenir. Şifre bu durumda da zorunludur.

## WooCommerce bağlantısı

1. WooCommerce'te **Ayarlar → Gelişmiş → REST API** bölümünden *Okuma/Yazma* yetkili bir anahtar oluşturulur.
2. Sitedeki her ürünün (ya da renk varyasyonunun) **SKU** alanına dükkân sistemindeki **barkod** yazılır. Eşleme bu alan üzerinden yapılır.
3. `.env` dosyasına şunlar eklenir:

```
WC_URL=https://dukkan-sitesi.com
WC_CONSUMER_KEY=ck_...
WC_CONSUMER_SECRET=cs_...
SYNC_INTERVAL_SECONDS=60
```

Bu ayarlar yoksa sistem çevrimdışı modda çalışır: satışlar normal şekilde kaydedilir, yalnızca site senkronu kapalıdır.

## Senkron nasıl çalışır

Dükkândaki sistem stoğun **tek doğru kaynağıdır**. Her turda iki adım işler:

1. **Siparişleri al:** Sitede yeni ya da değişmiş siparişler sorgulanır. `processing`, `on-hold` ve `completed` durumundaki siparişler dükkân stoğundan düşülür ve satış geçmişine **Online** olarak yazılır. Sonradan `cancelled`, `refunded` veya `failed` olan siparişlerin stoğu geri eklenir. Her sipariş kaydedildiği için aynı sipariş iki kez düşülmez. İlk çalıştırmada eski siparişler içe alınmaz.
2. **Stoğu gönder:** Stoğu değişen ürünlerin güncel miktarı siteye yazılır. Fark değil mutlak değer gönderildiği için yarıda kalan bir gönderimi tekrar denemek güvenlidir. Gönderim tek tek değil toplu yapılır (100 ürün = 1 istek).

**Hiçbir satış kaybolmaz.** Stok her değiştiğinde bir sürüm sayacı artar. Gönderim sürerken kasada yeni bir satış olursa ürün "gönderilecek" olarak kalır ve sonraki turda tekrar gönderilir. Stok değişiklikleri veritabanında atomik `stock = stock - n` şeklinde yapıldığı için kasa ve senkron aynı anda aynı ürüne dokunsa bile biri diğerinin yazdığını ezmez.

**Fazla satış görünür.** Son yumak iki turun arasında hem kasada hem sitede satılırsa dükkân stoğu eksiye (−1) düşer. Durum loglara yazılır ve kritik stok raporunda görünür. Siteye 0 yazılır.

**Sunucu yükü:** Değişiklik olmayan bir tur siteye yalnızca 1 istek atar. Testteki yoğun bir kış senaryosunda (40 iplik × 40 renk = 1600 ürün, tek turda 200 satış) en fazla 41 istek gitti.

`GET /sync/status` senkronun durumunu gösterir. `POST /sync/trigger` beklemeden bir tur çalıştırır.

## Testler

```bash
pytest
```

Toplam 18 test var ve hepsi WooCommerce REST API'yi taklit eden sahte bir siteye karşı çalışır (`tests/fake_woocommerce.py`). Kapsanan durumlar: ilk eşleme, kasa satışı, online sipariş, iptal, iki kanaldan satılan son yumak, gönderim sırasında gelen satış, sitenin erişilemez olması, sitede olmayan barkod, barkod değişikliği, 1600 ürünlük yük testi, güvenlik, saat dilimi ve eski veritabanının taşınması.

## Bilinen sınırlar

- Fiyatlar `Float` olarak tutuluyor. Kuruş hassasiyeti gerekirse `Numeric` ya da kuruş cinsinden tam sayıya geçilmeli.
- Senkron, sitedeki fiyatları değiştirmez. Yalnızca stoğu yönetir.
- Gerçek bir WooCommerce sitesine karşı henüz denenmedi. Testler, API'nin belgelenmiş davranışını taklit eden sahte bir siteyle yapıldı.

## Lisans

Tüm hakları saklıdır. Kod incelenmek üzere herkese açıktır. Kullanmak veya dağıtmak için izin gereklidir.
