"""MemeScout arama denemesi, 2. aşama: tam pipeline.

Kullanım (search klasöründen):
    .venv\\Scripts\\python.exe arama\\ara2.py "yarın sunumum var çok stresliyim"
    .venv\\Scripts\\python.exe arama\\ara2.py            (etkileşimli)
    .venv\\Scripts\\python.exe arama\\ara2.py --toplu arama\\deneme_sorgulari.json --qwen

Etkileşimli modda bir sorgudan sonra:
    "daha alaycı olsun", "daha az kaba", "daha sevimli"  -> aynı sorgu istenen tonla yeniden aranır (refine)
    "daha fazla"                                          -> sıradaki 5 sonuç
    boş satır                                             -> çıkış

Her çalıştırma arama/sonuc2.html dosyasına yazılır: adımlar, sonuçlar, reranker'ın gördüğü adaylar ve modellere
giden metinler. --toplu ile her sorgunun sayfası arama/sonuclar/<ad>.html olur. Bütün ara adımlar ayrıca
arama/kayitlar/ klasörüne kaydedilir.
Seçenekler: --llm xai|evren|openai (varsayılan xai), --ca-model, --rerank-model, -k, --toplu, --qwen, --tarif-qwensiz
--qwen: reranker'a giden aday havuzunu evren'deki qwen reranker'a da sıralatır; yalnızca karşılaştırmadır, sonucu değiştirmez.
Tarif yolunun adaylarını qwen reranker görsel tarifine göre yeniden sıralar; --tarif-qwensiz bunu kapatır.
Girdi Router'dan önce Grok'la iyileştirilir (deyimler açılır, tarif ve konuşma açıkça belirtilir); --iyilestirmesiz bunu kapatır.
--toplu bitince arama/sonuclar/<JSON dosyasının adı>.html bütün sorguların seçimlerini tek sayfada gösterir.
"""
import argparse
import base64
import html
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
sys.stdout.reconfigure(encoding="utf-8")
sys.stdin.reconfigure(encoding="utf-8")

from sentence_transformers import SentenceTransformer  # noqa: E402

from dizin import MODEL_ADI, Dizin  # noqa: E402
from modeller import LLM, HizliReranker, KararModeli, ModelHatasi  # noqa: E402
from pipeline import (ADAY_SAYISI, TARIF_ON_ADAY, TEPKI_GARANTISI, Aday, Calisma, Pipeline, Secim,  # noqa: E402
                      kayit_sozlugu, ton_cozumle)
from veri import MEMELER, Kart, kartlari_oku  # noqa: E402

KLASOR = Path(__file__).resolve().parent
SONUC_SAYFASI = KLASOR / "sonuc2.html"
SONUCLAR = KLASOR / "sonuclar"
KAYITLAR = KLASOR / "kayitlar"


def ozet(c: Calisma) -> list[str]:
    satirlar = []
    if c.iyilestirme:
        satirlar.append(f"Girdi iyileştirme ({c.iyilestirme['tur']}): {c.iyilestirme['metin']}")
    if c.router:
        satirlar.append(f"Router: {c.router['mod']} (güven {c.router['guven']:.2f}) → yol: {' + '.join(c.yollar)}")
    else:
        satirlar.append(f"Router: çalışmadı → yol: {' + '.join(c.yollar)}")
    if c.context:
        ca = c.context
        satirlar.append(f"Context Agent: iskelet: {ca['step_back']}")
        satirlar += [f"  tepki {no} ({t['tepki']}): {t['hyde']}" for no, t in enumerate(ca["tepkiler"], 1)]
        satirlar.append(f"  duygu: {', '.join(ca['duygu'])} · niyet: {', '.join(ca['niyet'])} · "
                        f"anahtar: {', '.join(ca['anahtar_kelimeler'])}{' · CİDDİ DURUM' if ca['ciddi'] else ''}")
    if c.ton:
        satirlar.append("Ton: " + ", ".join(f"{'daha' if y > 0 else 'daha az'} {t}" for t, y in c.ton.items()))
    if c.uyari:
        satirlar.append(f"Not: {c.uyari}")
    sirali = ["iyilestirme", "router", "context_agent", "arama", "reranker", "tarif", "toplam"]
    satirlar.append("Süreler: " + " · ".join(f"{ad} {c.sureler[ad]:.1f} sn" for ad in sirali if ad in c.sureler))
    satirlar += [f"Hata: {h}" for h in c.hatalar]
    return satirlar


def arama_notu(c: Calisma, indeks: int, yol: str = "durum") -> str:
    # Kart iki yolun adaylarında da olabilir; önce seçimi getiren yolun listesine bakılır.
    for liste in ((c.tarif_adaylari, c.adaylar) if yol == "tarif" else (c.adaylar, c.tarif_adaylari)):
        for sira, a in enumerate(liste, 1):
            if a.indeks == indeks:
                siralar = " · ".join(f"{ad} #{s}" for ad, s in a.siralar.items())
                return f"aday sırası #{sira} ({siralar})" + ("; " + "; ".join(a.notlar) if a.notlar else "")
    return ""


def yazdir(c: Calisma, dizin: Dizin) -> None:
    print(f'\n"{c.sorgu}"')
    for satir in ozet(c):
        print(satir)
    if c.qwen:
        ilk = [dizin.kartlar[o["indeks"]].id for o in c.qwen["siralama"][:5]]
        print(f"Qwen ({c.qwen['sure']:.1f} sn) ilk 5: {', '.join(ilk)}")
    if not c.secimler:
        print("\n(Önerilecek mem yok.)")
    for no, s in enumerate(c.secimler, 1):
        kart = dizin.kartlar[s.indeks]
        puan = f", uygunluk {s.uygunluk}/10" if s.uygunluk else ""
        tepki = f", tepki: {s.tepki}" if s.tepki else ""
        print(f"\n{no}. {kart.id}: {kart.ad}  [{s.yol} yolu{puan}{tepki}]")
        print(f"   neden: {s.neden}")
        print(f"   arama: {arama_notu(c, s.indeks, s.yol)}")
        if kart.uyari:
            print(f"   uyarı: {', '.join(kart.uyari)}")
        print(f"   görsel: {kart.gorsel.relative_to(MEMELER.parent)}")


def qwen_belgesi(kart: Kart, gorsel: bool) -> str:
    # "uygun değil" alanı verilmez: sıralama modeli onu olumsuz anlamıyla okuyamaz, konu benzerliği diye puanlar.
    metin = (f"{kart.ad}. {kart.durum} Örnek durumlar: {' / '.join(kart.ornek_durumlar[:3])}. "
             f"{kart.kulturel_bilgi[:180]}")
    return metin + (f" Görsel: {kart.vlm_aciklama}" if gorsel else "")


def qwen_karsilastir(c: Calisma, dizin: Dizin, qwen: HizliReranker) -> None:
    """Reranker'a giden aday havuzunu qwen reranker'a da sıralatıp c.qwen alanına yazar; sonucu değiştirmez."""
    if not c.rerank_havuzu:
        return
    gorsel = bool(c.tarif_adaylari) and not (c.context and c.context.get("ciddi"))
    bas = time.perf_counter()
    try:
        puanlar = qwen.sirala(c.sorgu, [qwen_belgesi(dizin.kartlar[i], gorsel) for i in c.rerank_havuzu])
    except ModelHatasi as hata:
        c.hatalar.append(str(hata))
        return
    sirali = sorted(zip(c.rerank_havuzu, puanlar), key=lambda x: -x[1])
    c.qwen = {"model": qwen.model, "sure": time.perf_counter() - bas,
              "siralama": [{"indeks": i, "puan": p} for i, p in sirali]}


def resim(kart) -> str:
    # Görsel sayfaya gömülür; sayfa başka bir cihazda da açılabilsin.
    tur = {".jpg": "jpeg", ".jpeg": "jpeg", ".png": "png", ".webp": "webp"}.get(kart.resim.suffix.lower(), "jpeg")
    return f"data:image/{tur};base64,{base64.b64encode(kart.resim.read_bytes()).decode()}"


STIL = """
  body { font-family: system-ui, sans-serif; background: #f7f8fa; color: #1f2933; margin: 0; padding: 24px 16px; }
  main { max-width: 980px; margin: 0 auto; }
  h1 { font-size: 20px; margin: 0 0 14px; white-space: pre-line; }
  h2 { font-size: 16px; margin: 28px 0 10px; }
  h3 { font-size: 16px; margin: 0 0 4px; }
  p { margin: 4px 0; font-size: 14px; }
  .kutu { background: #fff; border: 1px solid #e4e7eb; border-radius: 10px; padding: 14px 16px; }
  .adimlar { margin: 0 0 8px; padding-left: 20px; }
  .adimlar li { margin-bottom: 12px; font-size: 14px; }
  dl { display: grid; grid-template-columns: max-content 1fr; gap: 4px 12px; margin: 6px 0 0; }
  dt { color: #616e7c; }
  dd { margin: 0; }
  .olcu, .kimlik { color: #616e7c; font-size: 13px; overflow-wrap: anywhere; }
  .neden { font-size: 15px; }
  .uyari { color: #b44d12; font-size: 13px; }
  .not { color: #8a5a00; font-size: 13px; }
  .sonuc, .aday { display: flex; gap: 14px; background: #fff; border: 1px solid #e4e7eb; border-radius: 10px;
                  margin-bottom: 10px; }
  .sonuc { padding: 14px; }
  .aday { padding: 10px; }
  .aday.secili { border-color: #57a55a; background: #f2f9f2; }
  .gorsel { flex: none; border-radius: 6px; background-color: #f0f2f5; background-position: center;
            background-size: contain; background-repeat: no-repeat; }
  .buyuk { width: 180px; height: 180px; }
  .kucuk { width: 84px; height: 84px; }
  .baslik { font-weight: 600; }
  .sira { color: #616e7c; font-weight: 400; margin-right: 6px; }
  .rozet { display: inline-block; margin-left: 6px; padding: 1px 8px; border-radius: 999px; font-size: 12px;
           font-weight: 600; background: #e4e7eb; color: #52606d; }
  .rozet.secildi { background: #2f7d32; color: #fff; }
  details { margin-top: 14px; background: #fff; border: 1px solid #e4e7eb; border-radius: 10px; padding: 10px 14px; }
  summary { cursor: pointer; font-size: 14px; font-weight: 600; }
  pre { white-space: pre-wrap; overflow-wrap: anywhere; font-size: 12px; line-height: 1.5; margin: 10px 0 0; }
  @media (max-width: 600px) {
    .sonuc { flex-direction: column; }
    .buyuk { width: 100%; height: 240px; }
    .kucuk { width: 64px; height: 64px; }
  }
"""


def sayfa_yaz(c: Calisma, pipeline: Pipeline, dosya: Path = SONUC_SAYFASI) -> None:
    e = html.escape
    kartlar = pipeline.dizin.kartlar
    llm = {l["adim"]: l for l in c.llm}
    if "anlama" in llm:  # birleşik çağrı iki adımın yerini tutar
        llm.setdefault("girdi_iyilestirme", llm["anlama"])
        llm.setdefault("context_agent", llm["anlama"])
    rerank_no = {s.indeks: (no, s) for no, s in enumerate(c.rerank_secimleri, 1)}
    sonuc_no = {s.indeks: no for no, s in enumerate(c.secimler, 1)}
    qwen_no = {o["indeks"]: (no, o["puan"]) for no, o in enumerate(c.qwen["siralama"], 1)} if c.qwen else {}
    ek_tarif = len(c.rerank_havuzu) > len(c.adaylar)

    # Her görsel sayfaya bir kez gömülür; sonuçlar ve aday listesi aynı sınıfı kullanır.
    gomulu = sorted(set(sonuc_no) | {a.indeks for a in c.adaylar + c.tarif_adaylari})
    resim_stili = "\n".join(f'.g{i} {{ background-image: url("{resim(kartlar[i])}"); }}' for i in gomulu)

    def gorsel(i: int, sinif: str) -> str:
        return f'<div class="gorsel {sinif} g{i}" role="img" aria-label="{e(kartlar[i].ad)}"></div>'

    def model_notu(adim: str) -> str:
        l = llm[adim]
        return f'{e(l.get("model", ""))} · {l["sure"]:.1f} sn · {l["giris_token"]} → {l["cikis_token"]} token'

    adimlar = []
    if c.iyilestirme and "girdi_iyilestirme" in llm:
        adimlar.append(f'<li><b>Girdi iyileştirme</b> <span class="olcu">{model_notu("girdi_iyilestirme")}</span>'
                       f'<p>{e(c.iyilestirme["metin"])}</p><p class="olcu">tür: {e(c.iyilestirme["tur"])}. '
                       f"Router ve durum yolu bu metni, tarif yolu kullanıcının yazdığını kullanır.</p></li>")
    if c.router:
        r = c.router
        olasilik = ", ".join(f"{m} %{p * 100:.0f}" for m, p in r["olasiliklar"].items())
        iki_yol = f" (güven {pipeline.esik} eşiğinin altında, iki yol da çalıştı)" if len(c.yollar) > 1 else ""
        adimlar.append(f'<li><b>Router</b> <span class="olcu">{e(pipeline.karar.model)} · {r["sure"]:.1f} sn</span>'
                       f'<p>{e(olasilik)}; güven {r["guven"]:.2f} → yol: {e(" + ".join(c.yollar))}{iki_yol}</p></li>')
    else:
        adimlar.append(f'<li><b>Router</b> çalışmadı → yol: {e(" + ".join(c.yollar))}</li>')
    if c.context and "context_agent" in llm:
        ca = c.context
        alanlar = [("step-back", ca["step_back"])]
        alanlar += [(f"tepki {no}: {t['tepki']}", t["hyde"]) for no, t in enumerate(ca["tepkiler"], 1)]
        alanlar += [("duygu", ", ".join(ca["duygu"])), ("niyet", ", ".join(ca["niyet"])),
                    ("anahtar kelimeler", ", ".join(ca["anahtar_kelimeler"])),
                    ("ciddi durum", "evet" if ca["ciddi"] else "hayır")]
        tablo = "".join(f"<dt>{e(ad)}</dt><dd>{e(deger)}</dd>" for ad, deger in alanlar)
        adimlar.append(f'<li><b>Context Agent</b> <span class="olcu">{model_notu("context_agent")}</span>'
                       f"<dl>{tablo}</dl></li>")
    if c.adaylar:
        tepki_sayisi = len(c.context["tepkiler"]) if c.context else 0
        listeler = "Durum ve örnek durum vektörleri, anahtar kelime (BM25)" + (
            f", her tepki için bir HyDE vektörü ({tepki_sayisi} tane; ilki tam, diğerleri yarım ağırlıklı)"
            if tepki_sayisi else "")
        adimlar.append(f'<li><b>Hibrit arama</b> <span class="olcu">{c.sureler["arama"]:.1f} sn</span>'
                       f"<p>{listeler} RRF ile birleşti. Etiket, ceza ve ton çarpanlarından sonraki ilk {ADAY_SAYISI} "
                       f"adaya her tepkinin en iyi {TEPKI_GARANTISI} memi de eklendi; toplam {len(c.adaylar)} aday.</p></li>")
    qwenli_tarif = bool(c.tarif_adaylari) and "Qwen" in c.tarif_adaylari[0].siralar
    if c.tarif_adaylari:
        qwen_notu = f"; ilk {TARIF_ON_ADAY} adayı Qwen görsel tarifine göre yeniden sıraladı" if qwenli_tarif else ""
        ek = "; durum listesinde olmayanlar reranker'a da gitti" if ek_tarif else ""
        adimlar.append(f'<li><b>Tarif yolu</b> <span class="olcu">{c.sureler["tarif"]:.1f} sn · LLM yok</span>'
                       f"<p>Görsel tarifi vektörü ve BM25 RRF ile birleşti{qwen_notu}. "
                       f"İlk {len(c.tarif_adaylari)} aday{ek}.</p></li>")
    if "reranker" in llm:
        adimlar.append(f'<li><b>Reranker</b> <span class="olcu">{model_notu("reranker")}</span>'
                       f"<p>{len(c.rerank_havuzu)} aday arasından {len(c.rerank_secimleri)} tanesini seçti.</p></li>")
    if c.qwen:
        ortak = len({o["indeks"] for o in c.qwen["siralama"][:5]} & set(rerank_no))
        adimlar.append(f'<li><b>Karşılaştırma: Qwen reranker</b> <span class="olcu">{e(c.qwen["model"])} · '
                       f'{c.qwen["sure"]:.1f} sn · sonucu değiştirmez</span>'
                       f"<p>Aynı {len(c.rerank_havuzu)} adayı sıraladı. İlk 5'inden {ortak} tanesi reranker'ın "
                       f"seçimleri arasında. Her adayın Qwen sırası aşağıdaki listede.</p></li>")
    notlar = [f'<p class="uyari">Not: {e(c.uyari)}</p>'] if c.uyari else []
    notlar += [f'<p class="uyari">Hata: {e(h)}</p>' for h in c.hatalar]

    sonuclar = []
    for no, s in enumerate(c.secimler, 1):
        kart = kartlar[s.indeks]
        uyari = f'<p class="uyari">Uyarı: {e(", ".join(kart.uyari))}</p>' if kart.uyari else ""
        puan = f" · uygunluk {s.uygunluk}/10" if s.uygunluk else ""
        tepki = f" · tepki: {s.tepki}" if s.tepki else ""
        sonuclar.append(f"""
    <article class="sonuc">
      {gorsel(s.indeks, "buyuk")}
      <div>
        <h3>{no}. {e(kart.ad)}</h3>
        <p class="kimlik">{e(kart.id)} · {e(s.yol)} yolu{puan}{e(tepki)}</p>
        <p class="neden">{e(s.neden)}</p>
        {uyari}
        <p class="kimlik">{e(arama_notu(c, s.indeks, s.yol))}</p>
      </div>
    </article>""")

    def olcu(a: Aday, ad: str) -> str:
        deger = a.benzerlik[ad]
        if "anahtar" not in ad:
            return f"{ad} #{a.siralar[ad]} ({deger:.2f})"
        return f"{ad} #{a.siralar[ad]} ({f'BM25 {deger:.1f}' if deger > 0 else 'ortak kelime yok'})"

    def aday_listesi(liste: list[Aday], durum_yolu: bool) -> str:
        satirlar = []
        for sira, a in enumerate(liste, 1):
            kart = kartlar[a.indeks]
            secili = True
            if a.indeks in rerank_no:
                no, s = rerank_no[a.indeks]
                rozet = f"reranker {no}. seçim · {s.uygunluk}/10" + (f" · {s.tepki}" if s.tepki else "")
            elif a.indeks in sonuc_no:
                rozet = f"sonuçta {sonuc_no[a.indeks]}." + (" (reranker seçmedi)" if "reranker" in llm else "")
            else:
                rozet, secili = "seçilmedi", False
            if durum_yolu:
                metin = (f"<p>Durum: {e(kart.durum)}</p>"
                         f'<p class="olcu">Sorguya en yakın metni: “{e(a.en_yakin_durum)}”</p>')
                olculer = " · ".join(olcu(a, ad) for ad in a.siralar) + \
                    f" · RRF {a.rrf:.4f} × çarpan {a.carpan:.2f} = {a.puan:.4f}"
            else:
                metin = f"<p>Görsel tarifi: {e(kart.vlm_aciklama)}</p>"
                olculer = " · ".join(olcu(a, ad) for ad in a.siralar)
            if a.indeks in qwen_no:
                n, p = qwen_no[a.indeks]
                olculer += f" · Qwen #{n} ({p:.2f})"
            notu = f'<p class="not">{e("; ".join(a.notlar))}</p>' if a.notlar else ""
            satirlar.append(f"""
    <div class="aday{' secili' if secili else ''}">
      {gorsel(a.indeks, "kucuk")}
      <div>
        <p class="baslik"><span class="sira">#{sira}</span>{e(kart.ad)}
          <span class="rozet{' secildi' if secili else ''}">{e(rozet)}</span></p>
        <p class="kimlik">{e(kart.id)}</p>
        {metin}
        <p class="olcu">{e(olculer)}</p>
        {notu}
      </div>
    </div>""")
        return "".join(satirlar)

    bolumler = []
    if c.adaylar:
        bolumler.append(f"""
  <h2>Durum yolunun {len(c.adaylar)} adayı</h2>
  <p class="olcu">Hepsi reranker'a gitti. Sıra arama puanına göredir (RRF × çarpan); {ADAY_SAYISI}. adaydan sonrakiler bir
  tepkinin HyDE listesinde öne çıktığı için eklendi. Listelerdeki yerler {len(kartlar)} kart arasındadır; parantezde
  benzerlik var (vektörlerde kosinüs, anahtar kelimede BM25 puanı). Reranker yalnızca seçtiklerinin nedenini yazar.</p>
  {aday_listesi(c.adaylar, True)}""")
    if c.tarif_adaylari:
        ek = (" Durum listesinde olmayanlar reranker'a da gitti." if ek_tarif
              else " LLM reranker yok; sonuç bu sırayla verilir." if "durum" not in c.yollar else "")
        siralama = (f"RRF'nin ilk {TARIF_ON_ADAY} adayı Qwen ile görsel tarifine göre yeniden sıralandı"
                    if qwenli_tarif else "Görsel tarifi vektörü ve BM25 ile sıralandı")
        bolumler.append(f"""
  <h2>Tarif yolunun ilk {len(c.tarif_adaylari)} adayı</h2>
  <p class="olcu">{siralama}.{ek}</p>
  {aday_listesi(c.tarif_adaylari, False)}""")
    istemler = "".join(
        f"<details><summary>{baslik} giden metin</summary><pre>{e(llm[adim]['istem'])}</pre></details>"
        for adim, baslik in (("context_agent", "Context Agent'a"), ("reranker", "Reranker'a"))
        if "istem" in llm.get(adim, {}))

    dosya.write_text(f"""<!doctype html>
<html lang="tr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>MemeScout pipeline denemesi</title>
<style>{STIL}</style>
<style>
{resim_stili}
</style></head>
<body><main>
  <h1>"{e(c.sorgu)}"</h1>
  <section class="kutu">
    <ol class="adimlar">{"".join(adimlar)}</ol>
    <p class="olcu">Toplam {c.sureler["toplam"]:.1f} sn</p>
    {"".join(notlar)}
  </section>
  <h2>Sonuç</h2>
  {"".join(sonuclar) or "<p>Önerilecek mem yok.</p>"}
  {"".join(bolumler)}
  {istemler}
</main></body></html>
""", encoding="utf-8")


GENEL_STIL = """
  .sorgu { margin-bottom: 16px; }
  .sorgu h2 { margin: 0 0 6px; white-space: pre-line; }
  .sorgu h2 a { color: #1f2933; }
  .izgara { display: grid; grid-template-columns: repeat(auto-fill, minmax(170px, 1fr)); gap: 10px; margin-top: 10px; }
  .qwen-izgara { grid-template-columns: repeat(auto-fill, minmax(110px, 1fr)); }
  .mem { background: #f7f8fa; border: 1px solid #e4e7eb; border-radius: 8px; padding: 8px; }
  .mem.ortak { border-color: #57a55a; background: #f2f9f2; }
  .orta { width: 100%; height: 150px; }
  .minik { width: 100%; height: 80px; }
  .kisa { font-size: 12px; color: #3e4c59; margin-top: 4px; }
"""


def genel_bakis_yaz(calismalar: list[tuple[str, Calisma]], pipeline: Pipeline, dosya: Path) -> None:
    """Toplu denemenin tek sayfalık özeti: her sorgu için reranker'ın seçimleri ve varsa Qwen'in ilk 5'i."""
    e = html.escape
    kartlar = pipeline.dizin.kartlar
    gomulu = set()
    for _, c in calismalar:
        gomulu |= {s.indeks for s in c.secimler}
        if c.qwen:
            gomulu |= {o["indeks"] for o in c.qwen["siralama"][:5]}
    resim_stili = "\n".join(f'.g{i} {{ background-image: url("{resim(kartlar[i])}"); }}' for i in sorted(gomulu))

    bolumler = []
    for ad, c in calismalar:
        if c.router:
            router = f"Router: {c.router['mod']} (güven {c.router['guven']:.2f}) → {' + '.join(c.yollar)}"
        else:
            router = f"Router çalışmadı → {' + '.join(c.yollar)}"
        bilgi = [router, f"{c.sureler['toplam']:.1f} sn"]
        if c.context:
            bilgi.append("tepkiler: " + ", ".join(t["tepki"] for t in c.context["tepkiler"]))
        secilen = {s.indeks for s in c.secimler}
        memler = []
        for no, s in enumerate(c.secimler, 1):
            etiketler = [f"{s.uygunluk}/10"] if s.uygunluk else []
            etiketler += [s.tepki] if s.tepki else []
            etiketler += ["tarif yolu"] if s.yol == "tarif" else []
            memler.append(f'<div class="mem"><div class="gorsel orta g{s.indeks}" role="img" '
                          f'aria-label="{e(kartlar[s.indeks].ad)}"></div>'
                          f'<p class="baslik">{no}. {e(kartlar[s.indeks].ad)}</p>'
                          f'<p class="olcu">{e(" · ".join(etiketler))}</p><p class="kisa">{e(s.neden)}</p></div>')
        qwen = ""
        if c.qwen:
            kutular = "".join(
                f'<div class="mem{" ortak" if o["indeks"] in secilen else ""}"><div class="gorsel minik g{o["indeks"]}" '
                f'role="img" aria-label="{e(kartlar[o["indeks"]].ad)}"></div>'
                f'<p class="kisa">{no}. {e(kartlar[o["indeks"]].ad)}</p></div>'
                for no, o in enumerate(c.qwen["siralama"][:5], 1))
            qwen = (f"<p class='olcu'>Qwen reranker aynı havuzda ilk 5'e bunları koyardı (yeşil çerçeveliler "
                    f"reranker'ın da seçtikleri):</p><div class='izgara qwen-izgara'>{kutular}</div>")
        uyari = f'<p class="uyari">Not: {e(c.uyari)}</p>' if c.uyari else ""
        anlam = f"<p>→ {e(c.iyilestirme['metin'])}</p>" if c.iyilestirme else ""
        bolumler.append(f"""
  <section class="kutu sorgu">
    <h2><a href="{e(ad)}.html">"{e(c.sorgu)}"</a></h2>
    {anlam}
    <p class="olcu">{e(" · ".join(bilgi))}</p>
    {uyari}
    <div class="izgara">{"".join(memler) or "<p>Önerilecek mem yok.</p>"}</div>
    {qwen}
  </section>""")

    dosya.write_text(f"""<!doctype html>
<html lang="tr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>MemeScout toplu deneme</title>
<style>{STIL}{GENEL_STIL}</style>
<style>
{resim_stili}
</style></head>
<body><main>
  <h1>Toplu deneme: {len(calismalar)} sorgu</h1>
  <p class="olcu">Her sorguda reranker'ın (Grok) seçtiği memler. Sorguya tıklayınca bütün adımları gösteren sayfası açılır.</p>
  {"".join(bolumler)}
</main></body></html>
""", encoding="utf-8")


def kaydet(c: Calisma, dizin: Dizin) -> Path:
    KAYITLAR.mkdir(exist_ok=True)
    yol = KAYITLAR / f"{datetime.now():%Y%m%d-%H%M%S-%f}.json"  # aynı saniyedeki iki çalışma çakışmasın
    yol.write_text(json.dumps(kayit_sozlugu(c, dizin), ensure_ascii=False, indent=2), encoding="utf-8")
    return yol


def daha_fazla(c: Calisma, dizin: Dizin, k: int) -> None:
    gosterilen = {s.indeks for s in c.secimler}
    yol = "tarif" if c.yollar == ["tarif"] else "durum"
    liste = c.tarif_adaylari if yol == "tarif" else c.adaylar
    kalan = [a for a in liste if a.indeks not in gosterilen][:k]
    print("\nSıradaki sonuçlar (arama sırasıyla, reranker'sız):")
    for a in kalan:
        kart = dizin.kartlar[a.indeks]
        print(f"- {kart.id}: {kart.ad}  ({arama_notu(c, a.indeks, yol)})")
        # Bir sonraki "daha fazla" bunları tekrar göstermesin.
        c.secimler.append(Secim(a.indeks, "ek", "(daha fazla göster)"))


def main() -> None:
    p = argparse.ArgumentParser(description="MemeScout tam pipeline denemesi")
    p.add_argument("sorgu", nargs="*", help="arama metni; verilmezse etkileşimli mod")
    p.add_argument("-k", type=int, default=5, help="kaç sonuç (varsayılan 5)")
    p.add_argument("--llm", default="xai", choices=["xai", "evren", "openai", "opencode-go"], help="Context Agent ve reranker sağlayıcısı")
    p.add_argument("--router", default="llm", choices=["llm", "clef"], help="llm: girdi iyileştirmenin tarif olasılığı; clef: evren'deki sınıflandırıcı")
    p.add_argument("--ca-model", help="Context Agent modeli (varsayılan: sağlayıcının varsayılanı)")
    p.add_argument("--rerank-model", help="reranker modeli (varsayılan: sağlayıcının varsayılanı)")
    p.add_argument("--toplu", type=Path,
                   help='[{"ad": ..., "sorgu": ...}] biçiminde JSON; her sorgunun sayfası arama/sonuclar/<ad>.html olur')
    p.add_argument("--qwen", action="store_true",
                   help="aday havuzunu evren'deki qwen reranker'a da sıralatır (karşılaştırma, sonucu değiştirmez)")
    p.add_argument("--tarif-qwensiz", action="store_true", help="tarif yolunda qwen reranker kullanılmaz, RRF sırası kalır")
    p.add_argument("--iyilestirmesiz", action="store_true", help="girdi iyileştirme atlanır, Router kullanıcının yazdığına bakar")
    args = p.parse_args()

    print(f"{MODEL_ADI} yükleniyor...")
    model = SentenceTransformer(MODEL_ADI)
    model.max_seq_length = 256
    dizin = Dizin(kartlari_oku(), model)
    llm = LLM(args.llm)
    qwen = HizliReranker()
    pipeline = Pipeline(dizin, KararModeli() if args.router == "clef" else None, llm, ca_model=args.ca_model, rerank_model=args.rerank_model,
                        tarif_siralayici=None if args.tarif_qwensiz else qwen, iyilestir=not args.iyilestirmesiz)
    print(f"{len(dizin.kartlar)} kart hazır. LLM: {args.llm} / {args.ca_model or llm.model} (Context Agent), "
          f"{args.rerank_model or llm.model} (reranker)"
          + ("" if args.iyilestirmesiz else ", girdi iyileştirme açık")
          + ("" if args.tarif_qwensiz else f", tarif yolunda {qwen.model}")
          + (", durum havuzunda Qwen karşılaştırması" if args.qwen else ""))

    def calistir(sorgu: str, ton=None, dosya: Path = SONUC_SAYFASI) -> Calisma:
        c = pipeline.calistir(sorgu, ton=ton, k=args.k)
        if args.qwen:
            qwen_karsilastir(c, dizin, qwen)
        yazdir(c, dizin)
        sayfa_yaz(c, pipeline, dosya)
        print(f"\nSonuç sayfası: {dosya}\nAra adımlar: {kaydet(c, dizin)}")
        return c

    if args.toplu:
        SONUCLAR.mkdir(exist_ok=True)
        calismalar = [(oge["ad"], calistir(oge["sorgu"], dosya=SONUCLAR / f"{oge['ad']}.html"))
                      for oge in json.loads(args.toplu.read_text(encoding="utf-8"))]
        # Genel bakış JSON dosyasının adını alır; farklı sorgu dosyaları birbirinin sayfasını ezmesin.
        genel = SONUCLAR / f"{args.toplu.stem}.html"
        genel_bakis_yaz(calismalar, pipeline, genel)
        print(f"\nGenel bakış: {genel}")
        return
    if args.sorgu:
        calistir(" ".join(args.sorgu))
        return
    son = None
    while True:
        try:
            metin = input("\nsorgu> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not metin:
            break
        ton = ton_cozumle(metin)
        if son and metin.lower().startswith("daha fazla"):
            daha_fazla(son, dizin, args.k)
        elif son and ton and len(metin) <= 40:
            birlesik = {**(son.ton or {}), **ton}
            son = calistir(son.sorgu, ton=birlesik)
        else:
            son = calistir(metin)


if __name__ == "__main__":
    main()
