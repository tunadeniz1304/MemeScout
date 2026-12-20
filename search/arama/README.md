# MemeScout arama denemesi

Bu klasör, `docs/architecture.md`'deki arama akışını etiketli kartlar üzerinde çalıştırır. Kurulum ve demo için bir üst klasördeki `README.md`'ye bak.

## 1. aşama: LLM'siz hibrit arama (B2 baseline)

Kaynak: `MEMELER/labels/memescout_labels.yaml` (Grok'un kartları).

Üç ayrı sıralama yapılır, RRF (k=60) ile birleştirilir. Mod tespiti yok.

| Sıralama | Yöntem | Alanlar |
|---|---|---|
| anahtar kelime | BM25, kelimenin ilk 5 harfi kök sayılır | `ad`, `kaynak`, `kulturel_bilgi`, `anahtar_kelimeler` |
| durum | bge-m3 vektörleri; kartın puanı en benzer örnektir | `durum` ve her `ornek_durumlar` maddesi ayrı |
| tarif | bge-m3 vektörleri | `vlm_aciklama` |

Hiçbir model eğitilmez. bge-m3 ilk çalıştırmada indirilir (yaklaşık 2.2 GB). Kartların vektörleri bir kez hesaplanıp `onbellek/` klasörüne yazılır; kartlar değişince kendiliğinden yeniden hesaplanır.

## Çalıştırma

`search` klasöründen:

```bash
.venv\Scripts\python.exe arama\ara.py "teslim tarihine iki saat kaldı daha başlamadım"
.venv\Scripts\python.exe arama\ara.py
```

İkinci komut etkileşimli modu açar; boş satır girince çıkar. Model her açılışta bir kez yüklenir (birkaç saniye). Çok sorgu denenecekse etkileşimli mod daha hızlıdır.

Her sorgunun ilk 5 sonucu ekrana ve görselleriyle `arama/sonuc.html` dosyasına yazılır. Her sonuçta üç bilgi görünür: üç sıralamadaki yeri, sorguya en yakın örnek durum ve görselin yolu.

## 2. aşama: tam pipeline

```bash
.venv\Scripts\python.exe arama\ara2.py
```

| Adım | Ne yapar | Model |
|---|---|---|
| Girdi iyileştirme | Kullanıcının yazdığını açık ve düz bir Türkçeye çevirir: durumda deyim ve argoyu açar ("Kıza abayı yaktım" → "Bir kıza karşı güçlü romantik duygular beslemeye başladım"), konuşmayı özetler, tarifi "Görselinde … olan bir mem arıyorum" diye yazar. Router ve durum yolu bu metni, tarif yolu kullanıcının yazdığını kullanır | LLM |
| Router | Girdi durum mu tarif mi; güven 0.7'nin altındaysa iki yol da çalışır | `clef` (evren, `/v1/systemone`) |
| Context Agent | Durumun step-back iskeleti; kullanıcının verebileceği 2-3 farklı tepki ve her biri için bir HyDE cümlesi; duygu ve niyet etiketleri; anahtar kelimeler; ciddi durum işareti. Girdi bir konuşmaysa son mesaja verilecek cevabı düşünür | LLM (varsayılan xAI `grok-4.20-0309-non-reasoning`) |
| Hibrit arama | Sıralamaları RRF ile birleştirir: ham sorgu `durum` ve `ornek_durumlar` vektörlerinde, anahtar kelimeler BM25'te, her tepkinin HyDE cümlesi ayrı bir listede (ilk tepki tam, diğerleri yarım ağırlıkla) | bge-m3 (yerel) |
| Puan ayarı | Context Agent'ın etiketlerinden kartta bulunan her biri puanı ×1.15 artırır; yedek niyet `tepki_gosterme` sayılmaz. Sorgu kartın `uygun_olmayan_durumlar` alanına daha yakınsa puan yarıya iner. Refine tonu da etiketlere eşlenir | – |
| Aday listesi | Ortak sıralamanın ilk 30'u; her tepkinin HyDE listesindeki ilk 3 mem de eklenir | – |
| Reranker | Adaylar arasından 5 mem seçer, her biri için "neden" ve hangi tepkiyi anlattığını yazar. İlk seçim en uygun mem olur; sonrakileri farklı tepkilere yaymaya çalışır | LLM |
| Tarif yolu | `vlm_aciklama` vektörleri ve BM25 ile RRF; ilk 20 adayı qwen reranker görsel tarifine göre yeniden sıralar. LLM kullanılmaz | bge-m3 (yerel), `qwen3-reranker-8b` (evren, `/rerank`) |

Router emin olamayıp iki yol birlikte çalışırsa tarif yolunun adayları da reranker'a gider. Reranker o zaman adayların görsel tarifini de görür ve hepsini birlikte değerlendirir; sonuçlar sonradan ayrıca karıştırılmaz. Router'ın tahmini (hangi okuma, yüzde kaç) de reranker'a gider; tarif ağır basıyorsa tarif adayları havuzun başına konur.

BM25 iki dizinde de durak kelimeleri ("sonra", "gibi", "için", "ve"…) saymaz.

Context Agent durumu ciddi olarak işaretlerse (ölüm, ağır hastalık, büyük kayıp) şaka memi önerilmez. Reranker yalnızca destek ya da teselli anlamı taşıyan memleri seçer; böyle bir mem yoksa sonuç boş kalır ve bir not gösterilir.

Etkileşimli modda bir sorgudan sonra şu komutlar kullanılabilir:
- `daha alaycı olsun`, `daha az kaba`, `daha sevimli`: aynı sorgu istenen tonla yeniden aranır.
- `daha fazla`: sıradaki 5 aday gösterilir.

Her çalıştırmanın sonucu görselleri gömülü olarak `arama/sonuc2.html` dosyasına yazılır. Sayfada şunlar bulunur:
- her adımın çıktısı;
- sonuçlar;
- reranker'ın gördüğü 30 aday: her listedeki sırası, benzerliği, puan çarpanı ve reranker'ın kararı;
- Context Agent'a ve reranker'a giden metinler.

Bütün ara adımlar ayrıca `arama/kayitlar/` klasörüne kaydedilir: Router kararı, Context Agent çıktısı, adayların sıraları ve puan çarpanları, reranker seçimleri, modellere giden metinler, süreler ve token sayıları.

Model değiştirmek için:
- `--llm xai|evren|openai` sağlayıcıyı değiştirir.
- `--ca-model` ve `--rerank-model` model adını değiştirir (ör. `--rerank-model grok-4.7`).

Toplu deneme: `--toplu arama\deneme_sorgulari.json` dosyadaki her sorguyu tek seferde çalıştırır. Her sorgunun sayfası `arama/sonuclar/<ad>.html` olur; `arama/sonuclar/<JSON dosyasının adı>.html` (ör. `deneme_sorgulari.html`) bütün sorguların seçimlerini görselleriyle tek sayfada gösterir. `--qwen` reranker'a giden aday havuzunu evren'deki qwen reranker'a da sıralatır ve sayfada her adayın Qwen sırasını gösterir; sonucu değiştirmez. `--tarif-qwensiz` tarif yolunda Qwen'i kapatır. `--iyilestirmesiz` girdi iyileştirmeyi kapatır; Router kullanıcının yazdığına bakar.

`anahtar_testi.py` ve `xai_testi.py` (`search` klasöründe) anahtarları dener ve değerlerini yazdırmaz.

API anahtarlarını sohbete yazma; `search/.env` dosyasına kendin ekle (`.env.example`'dan kopyala).
