"""Bir mem için üç tür arama türetir (durum, konuşma, tarif), hepsini pipeline'dan geçirir ve
her adımı görselli bir inceleme sayfasına yazar.

Kullanım (search klasöründen):
    .venv\\Scripts\\python.exe arama\\incele.py IMG-20211115-WA0006

Sorgular ilk çalıştırmada Grok'a türettirilip arama/inceleme/<id>-sorgular.json dosyasına yazılır;
dosyayı elle değiştirip betiği yeniden çalıştırırsan senin sorgularınla arar.
Not: Sorgular karttan türetildiği için bu bir değerlendirme değil, adımları görmek için bir denemedir.
"""
import base64
import html
import json
import os
import sys

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
sys.stdout.reconfigure(encoding="utf-8")

from sentence_transformers import SentenceTransformer  # noqa: E402

from ara2 import KLASOR  # noqa: E402
from dizin import MODEL_ADI, Dizin  # noqa: E402
from modeller import LLM, KararModeli  # noqa: E402
from pipeline import Calisma, Pipeline, kayit_sozlugu  # noqa: E402
from veri import Kart, kartlari_oku  # noqa: E402

INCELEME = KLASOR / "inceleme"

SORGU_SEMA = {"type": "object",
              "properties": {"durum": {"type": "string"}, "konusma": {"type": "string"}, "tarif": {"type": "string"}},
              "required": ["durum", "konusma", "tarif"], "additionalProperties": False}


def sorgu_turet(llm: LLM, kart: Kart) -> dict:
    kullanici = f"""Aşağıda bir memin kartı var. Bu memi bulmak isteyen gerçek bir kullanıcının MemeScout'a
yazabileceği üç farklı girdi üret:
1. durum: Kullanıcının kendi başına gelen bir durumu anlatan tek cümle, gündelik dille. Memin adını ya da karakterini söyleme.
2. konusma: Kullanıcının yapıştırabileceği 2-4 satırlık kısa bir WhatsApp konuşması ("Ayşe: ...", "Ben: ..." biçiminde).
   Konuşma, bu memle cevap verilecek bir anla bitsin.
3. tarif: Memi görselinden hatırlayan birinin yazacağı kısa bir arama (ör. "... yapan adam").
Kurallar: Karttaki cümleleri ve örnekleri kopyalama, kartta geçen kelimeleri olabildiğince kullanma; kendi cümlelerinle yaz.

Kart:
ad: {kart.ad}
durum: {kart.durum}
örnek durumlar: {' / '.join(kart.ornek_durumlar)}
kültürel bilgi: {kart.kulturel_bilgi}
görsel tarifi: {kart.vlm_aciklama}"""
    cevap, _ = llm.json_iste("Sen MemeScout için deneme sorgusu yazan bir yardımcısın. Yalnızca istenen JSON'u döndür.",
                             kullanici, SORGU_SEMA, "sorgular")
    return cevap


def resim(kart: Kart) -> str:
    # Görsel sayfaya gömülür; sayfa başka bir cihazda da açılabilsin.
    tur = {".jpg": "jpeg", ".jpeg": "jpeg", ".png": "png", ".webp": "webp"}.get(kart.gorsel.suffix.lower(), "jpeg")
    return f"data:image/{tur};base64,{base64.b64encode(kart.gorsel.read_bytes()).decode()}"


def metin_raporu(tur: str, c: Calisma, dizin: Dizin) -> list[str]:
    s = [f"\n=== {tur.upper()}: {c.sorgu!r}"]
    if c.router:
        olas = ", ".join(f"{m} {p:.2f}" for m, p in c.router["olasiliklar"].items())
        s.append(f"Router: {c.router['mod']} (güven {c.router['guven']:.2f}; {olas}) → yol: {' + '.join(c.yollar)}")
    if c.context:
        ca = c.context
        s += [f"Step-back: {ca['step_back']}"]
        s += [f"Tepki {no} ({t['tepki']}): {t['hyde']}" for no, t in enumerate(ca["tepkiler"], 1)]
        s += [f"Etiketler: duygu {ca['duygu']} · niyet {ca['niyet']} · ciddi {ca['ciddi']}",
              f"Anahtar kelimeler: {ca['anahtar_kelimeler']}"]
    for yol, iz in c.izlenen.items():
        siralar = " · ".join(f"{ad} #{n} ({iz['benzerlik'][ad]:.2f})" for ad, n in iz["siralar"].items())
        ek = ""
        if yol == "durum":
            ek = (f" | RRF #{iz['rrf_sirasi']} → çarpanlarla #{iz['son_sira']} (çarpan {iz['carpan']:.2f}"
                  f"{'; ' + '; '.join(iz['notlar']) if iz['notlar'] else ''}) | ilk 30: {'evet' if iz.get('aday_mi') else 'hayır'}"
                  f" | reranker sırası: {iz.get('reranker_sirasi') or '-'}"
                  f"\n   en yakın kart cümlesi: {iz['en_yakin_durum']!r} · uygun olmayana benzerlik {iz['ceza_benzerligi']:.2f}")
        else:
            ek = f" | son sıra #{iz['son_sira']}"
        s.append(f"Hedef mem, {yol} yolu: {siralar}{ek}")
    s.append("Sonuç: " + " | ".join(f"{no}. {dizin.kartlar[x.indeks].id}" for no, x in enumerate(c.secimler, 1))
             + (f" | Not: {c.uyari}" if c.uyari else ""))
    s.append("Süreler: " + " · ".join(f"{ad} {v:.1f} sn" for ad, v in c.sureler.items()))
    return s


def html_bolumu(tur: str, c: Calisma, dizin: Dizin, hedef: int) -> str:
    e = html.escape
    parca = [f'<section><h2>{e(tur.capitalize())}</h2><pre class="sorgu">{e(c.sorgu)}</pre>']
    if c.router:
        olas = ", ".join(f"{m} {p:.2f}" for m, p in c.router["olasiliklar"].items())
        parca.append(f"<h3>1. Router (clef)</h3><p>{e(c.router['mod'])}, güven {c.router['guven']:.2f} ({e(olas)}) → "
                     f"çalışan yol: <b>{e(' + '.join(c.yollar))}</b> · {c.sureler.get('router', 0):.1f} sn</p>")
    if c.context:
        ca = c.context
        tepki_satirlari = "".join(f"<tr><th>Tepki {no}: {e(t['tepki'])}</th><td>{e(t['hyde'])}</td></tr>"
                                  for no, t in enumerate(ca["tepkiler"], 1))
        parca.append(f"""<h3>2. Context Agent</h3><table>
<tr><th>Step-back</th><td>{e(ca['step_back'])}</td></tr>
{tepki_satirlari}
<tr><th>Duygu / niyet</th><td>{e(', '.join(ca['duygu']))} / {e(', '.join(ca['niyet']))}</td></tr>
<tr><th>Anahtar kelimeler</th><td>{e(', '.join(ca['anahtar_kelimeler']))}</td></tr>
<tr><th>Ciddi mi</th><td>{'evet' if ca['ciddi'] else 'hayır'}</td></tr></table>
<p class="kucuk">{c.sureler.get('context_agent', 0):.1f} sn</p>""")
    for yol, iz in c.izlenen.items():
        satirlar = "".join(f"<tr><td>{e(ad)}</td><td>#{n}</td><td>{iz['benzerlik'][ad]:.2f}</td></tr>"
                           for ad, n in iz["siralar"].items())
        ozet = ""
        if yol == "durum":
            ozet = (f"<p>RRF sırası #{iz['rrf_sirasi']}, çarpanlarla son sıra <b>#{iz['son_sira']}</b> "
                    f"(çarpan {iz['carpan']:.2f}{e('; ' + '; '.join(iz['notlar'])) if iz['notlar'] else ''}). "
                    f"İlk 30 adayda: <b>{'evet' if iz.get('aday_mi') else 'hayır'}</b>. "
                    f"Reranker sırası: <b>{iz.get('reranker_sirasi') or 'seçmedi'}</b>.</p>"
                    f"<p class='kucuk'>Sorguya en yakın kart cümlesi: “{e(iz['en_yakin_durum'])}” · "
                    f"uygun olmayan durumlara benzerlik {iz['ceza_benzerligi']:.2f}</p>")
        else:
            ozet = f"<p>Tarif yolunda son sıra: <b>#{iz['son_sira']}</b></p>"
        parca.append(f"<h3>3. Hibrit arama: hedef mem ({e(yol)} yolu)</h3>"
                     f"<table><tr><th>Sıralama</th><th>Sıra</th><th>Benzerlik / puan</th></tr>{satirlar}</table>{ozet}")
    liste = c.adaylar if c.adaylar else c.tarif_adaylari
    if liste:
        satirlar = "".join(
            f"<tr{' class=hedef' if a.indeks == hedef else ''}><td>{no}</td><td>{e(dizin.kartlar[a.indeks].ad)}</td>"
            f"<td>{e(' · '.join(f'{ad} #{s}' for ad, s in a.siralar.items()))}</td><td>{a.carpan:.2f}</td>"
            f"<td>{e('; '.join(a.notlar))}</td></tr>" for no, a in enumerate(liste[:10], 1))
        parca.append(f"<h3>4. İlk 10 aday</h3><table><tr><th>#</th><th>Mem</th><th>Sıralar</th><th>Çarpan</th><th>Not</th></tr>{satirlar}</table>")
    kartlar = []
    for no, s in enumerate(c.secimler, 1):
        k = dizin.kartlar[s.indeks]
        puan = f" · {s.uygunluk}/10" if s.uygunluk else ""
        kartlar.append(f"""<article{' class=hedef' if s.indeks == hedef else ''}><img src="{resim(k)}" alt="{e(k.ad)}">
<div><h4>{no}. {e(k.ad)}</h4><p class="kucuk">{e(k.id)} · {e(s.yol)} yolu{puan}</p><p>{e(s.neden)}</p></div></article>""")
    baslik = "5. Reranker ve sonuç" if c.context else "5. Sonuç"
    parca.append(f"<h3>{baslik}</h3>{''.join(kartlar) or '<p>Önerilecek mem yok.</p>'}")
    if c.uyari:
        parca.append(f"<p class='uyari'>{e(c.uyari)}</p>")
    parca.append(f"<p class='kucuk'>Süreler: {e(' · '.join(f'{ad} {v:.1f} sn' for ad, v in c.sureler.items()))}</p></section>")
    return "".join(parca)


def main() -> None:
    hedef_adi = sys.argv[1] if len(sys.argv) > 1 else "IMG-20211115-WA0006"
    print(f"{MODEL_ADI} yükleniyor...")
    model = SentenceTransformer(MODEL_ADI)
    model.max_seq_length = 256
    dizin = Dizin(kartlari_oku(), model)
    hedef = next(i for i, k in enumerate(dizin.kartlar) if hedef_adi in (k.id, k.gorsel.stem, k.gorsel.name))
    kart = dizin.kartlar[hedef]
    llm = LLM("xai")
    pipeline = Pipeline(dizin, KararModeli(), llm)

    INCELEME.mkdir(exist_ok=True)
    sorgu_dosyasi = INCELEME / f"{kart.id}-sorgular.json"
    if sorgu_dosyasi.exists():
        sorgular = json.loads(sorgu_dosyasi.read_text(encoding="utf-8"))
    else:
        sorgular = sorgu_turet(llm, kart)
        sorgu_dosyasi.write_text(json.dumps(sorgular, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Hedef mem: {kart.id}: {kart.ad}\nTüretilen sorgular: {json.dumps(sorgular, ensure_ascii=False, indent=2)}")

    calismalar = {tur: pipeline.calistir(sorgu, izle=hedef) for tur, sorgu in sorgular.items()}
    for tur, c in calismalar.items():
        print("\n".join(metin_raporu(tur, c, dizin)))

    e = html.escape
    (INCELEME / f"{kart.id}.json").write_text(json.dumps(
        {tur: kayit_sozlugu(c, dizin) for tur, c in calismalar.items()}, ensure_ascii=False, indent=2), encoding="utf-8")
    sayfa = INCELEME / f"{kart.id}.html"
    sayfa.write_text(f"""<!doctype html><html lang="tr"><head><meta charset="utf-8"><title>Pipeline incelemesi: {e(kart.ad)}</title>
<style>
  body {{ font-family: system-ui, sans-serif; background: #f7f8fa; color: #1f2933; margin: 0; padding: 24px; max-width: 1000px; }}
  header {{ display: flex; gap: 16px; background: #fff; border: 1px solid #e4e7eb; border-radius: 10px; padding: 14px; }}
  header img {{ width: 220px; object-fit: contain; border-radius: 6px; }}
  section {{ background: #fff; border: 1px solid #e4e7eb; border-radius: 10px; padding: 16px; margin-top: 16px; }}
  h1 {{ font-size: 20px; margin: 0 0 6px; }} h2 {{ font-size: 18px; margin: 0 0 8px; }} h3 {{ font-size: 15px; margin: 16px 0 6px; color: #3e4c59; }}
  h4 {{ font-size: 15px; margin: 0 0 4px; }} p {{ margin: 4px 0; font-size: 14px; }}
  pre.sorgu {{ background: #f0f4f8; padding: 10px; border-radius: 6px; white-space: pre-wrap; font-size: 14px; }}
  table {{ border-collapse: collapse; font-size: 13px; width: 100%; }} th, td {{ border-bottom: 1px solid #e4e7eb; padding: 5px 8px; text-align: left; vertical-align: top; }}
  th {{ color: #616e7c; font-weight: 600; }} tr.hedef, article.hedef {{ background: #fff8e1; }}
  article {{ display: flex; gap: 12px; border: 1px solid #e4e7eb; border-radius: 8px; padding: 10px; margin: 8px 0; }}
  article img {{ width: 120px; height: 120px; object-fit: contain; background: #f0f2f5; border-radius: 6px; flex: none; }}
  .kucuk {{ color: #616e7c; font-size: 12px; }} .uyari {{ color: #b44d12; }}
</style></head><body>
<header><img src="{resim(kart)}" alt="{e(kart.ad)}"><div>
<h1>Hedef mem: {e(kart.ad)}</h1><p class="kucuk">{e(kart.id)}</p>
<p><b>Durum:</b> {e(kart.durum)}</p><p><b>Örnek durumlar:</b> {e(' / '.join(kart.ornek_durumlar))}</p>
<p><b>Etiketler:</b> {e(', '.join(kart.duygu + kart.niyet + kart.mekanizma))}</p>
<p class="kucuk">Sarı satırlar hedef memi gösterir. Sorgular karttan türetildi; bu bir değerlendirme değil, adımları görmek için bir deneme.</p>
</div></header>
{''.join(html_bolumu(tur, c, dizin, hedef) for tur, c in calismalar.items())}
</body></html>""", encoding="utf-8")
    print(f"\nİnceleme sayfası: {sayfa}")


if __name__ == "__main__":
    main()
