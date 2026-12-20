// MemeScout arama sayfası. Olay kaydı, sunucu isteği ve dinamik ikon ortak.js'tedir. Sunucudan ve modelden gelen
// bütün metinler textContent ile yazılır; sayfaya hiçbir zaman HTML olarak eklenmez.
'use strict'

const BEKLEME_YAZILARI = [
  'Ne demek istediğini anlamaya çalışıyorum…',
  'Havuzdaki meme\'ler arasında benzer durumlara bakıyorum…',
  'Adayları karşılaştırıyorum…',
  'En uygun 10 meme’i seçiyorum…',
]

let sonSorguId = null
let sonAramaNo = 0
let araniyor = null // { baslangic: ms } arama sürerken
let onizleme = []

sayfa.ekran = () => {
  if (!$('#buyutec').hidden) return 'buyutec'
  if (araniyor) return 'bekleme'
  return $('#sonuclar').childElementCount ? 'sonuclar' : 'arama'
}
sayfa.ayrilirken = () => {
  if (araniyor) kaydet('aramadan_ayrildi', { gecen_ms: Math.round(performance.now() - araniyor.baslangic) })
}

// ------------------------------------------------------------------ açılış

async function basla() {
  kaydet('sayfa_acildi', { genislik: innerWidth, yukseklik: innerHeight, dokunmatik: matchMedia('(pointer: coarse)').matches ? 1 : 0 })
  try {
    aramayiAc(await kimlikAl())
  } catch (hata) {
    $('#acilis-hatasi').textContent = hata.message
  }
}

function aramayiAc(ben) {
  $('#arama').hidden = false
  onizleme = ben.onizleme || []
  ikonuBaslat(onizleme)
  kalaniYaz(ben.kalan)
  if (ben.meme_sayisi) {
    $('#meme-sayisi').textContent = ben.meme_sayisi
    BEKLEME_YAZILARI[1] = `${ben.meme_sayisi} meme arasında benzer durumlara bakıyorum…`
  }
  sablonSeridiniYaz()
  $('#sorgu').focus()
}

// --- kendi meme'ini yarat: şablon şeridi --------------------------------------------------------

// Şablonlar yavaşça kayan bir şeritte durur (kaydırma için liste iki kez yazılır); başlığa tıklayınca hepsi ızgara olur.
async function sablonSeridiniYaz() {
  let veri
  try { veri = await istek('/api/sablonlar') } catch { return }
  const liste = [...veri.sablonlar].sort(() => Math.random() - 0.5)
  if (!liste.length) return
  const kart = (s, kopya) => {
    const li = oge('li')
    if (kopya) li.setAttribute('aria-hidden', 'true')
    const a = oge('a', 'sablon')
    a.href = `/meme/${encodeURIComponent(s.id)}#uretici`
    a.dataset.izle = 'sablon-sec'
    if (kopya) a.tabIndex = -1
    const resim = document.createElement('img')
    resim.src = `/gorsel/${encodeURIComponent(s.id)}`
    resim.alt = ''
    resim.loading = 'lazy'
    a.append(resim, oge('span', '', s.ad))
    li.append(a)
    return li
  }
  const seritCiz = () => {
    $('#sablon-seridi').replaceChildren(...liste.map((s) => kart(s, false)), ...liste.map((s) => kart(s, true)))
    $('#sablon-seridi').style.setProperty('--sure', `${liste.length * 3}s`)
  }
  seritCiz()
  $('#yarat').hidden = false
  $('#veya').hidden = false
  $('#yarat-dugmesi').addEventListener('click', () => {
    const acik = $('#yarat-dugmesi').getAttribute('aria-expanded') !== 'true'
    $('#yarat-dugmesi').setAttribute('aria-expanded', String(acik))
    $('#sablon-kaydirma').classList.toggle('izgara', acik)
    $('#yarat-ipucu').textContent = acik ? 'Şeridi göster' : 'Tümünü gör'
    if (acik) $('#sablon-seridi').replaceChildren(...liste.map((s) => kart(s, false)))
    else seritCiz()
    kaydet(acik ? 'sablon_tumu' : 'sablon_serit', {})
  })
}

// --- sana özel meme: arama sürerken arkada şablon aranır ----------------------------------------

const DAR_EKRAN = matchMedia('(max-width: 900px)')
let sonOzel = null

function ozelKartlari(veri) {
  return veri.memeler.map((m) => {
    const kutu = oge('figure', 'ozel-meme')
    const resim = document.createElement('img')
    resim.src = m.gorsel
    resim.alt = `${m.ad} şablonuyla üretilen meme`
    const alt = oge('figcaption')
    const ad = oge('a', 'meme-baglantisi', m.ad)
    ad.href = `/meme/${encodeURIComponent(m.id)}#uretici`
    ad.target = '_blank'
    ad.rel = 'noopener'
    ad.dataset.izle = 'ozel-sablon'
    const eylemler = oge('div', 'meme-eylemleri')
    eylemler.append(...uretimEylemleri(m.gorsel, `memescout-${m.id}`, m.ad))
    alt.append(ad, eylemler)
    kutu.append(resim, alt)
    return kutu
  })
}

// Masaüstünde sonuçların sağında panel; dar ekranda 3. sonucun arkasına giren, yana kaydırılan tek satırlık şerit.
function sanaOzelYerlestir() {
  $('#sonuclar .ozel-serit')?.remove()
  if (!sonOzel) return
  if (DAR_EKRAN.matches) {
    $('#sana-ozel').hidden = true
    $('#sonuc-duzeni').classList.remove('ozelli')
    const li = oge('li', 'ozel-serit')
    li.append(oge('h2', '', 'Sana özel meme de oluşturduk'), oge('p', 'soluk', 'Yana kaydır; durumuna uyan şablonlara senin cümlenle yazdık.'))
    const serit = oge('div', 'ozel-serit-liste')
    serit.append(...ozelKartlari(sonOzel))
    li.append(serit)
    const sonuclar = $('#sonuclar')
    sonuclar.insertBefore(li, sonuclar.children[3] || null)
  } else {
    $('#sana-ozel-liste').replaceChildren(...ozelKartlari(sonOzel))
    $('#sana-ozel').hidden = false
    $('#sonuc-duzeni').classList.add('ozelli')
  }
}
DAR_EKRAN.addEventListener('change', sanaOzelYerlestir)

function sanaOzelYaz(veri, aramaNo) {
  if (aramaNo !== sonAramaNo || !veri.memeler.length) return
  sonOzel = veri
  // Sonuçlar henüz gelmediyse şerit, sonuçlar yazılınca yerleştirilir.
  if (!DAR_EKRAN.matches || $('#sonuclar').children.length) sanaOzelYerlestir()
  kaydet('sana_ozel_geldi', { adet: veri.memeler.length, sablonlar: veri.memeler.map((m) => m.id).join(',') })
}

function kalaniYaz(kalan) {
  if (!kalan) return
  // Hak bolken satır gizli kalır; sınıra yaklaşınca görünür.
  $('#kalan').textContent = kalan.saatlik === 0 ? 'Bu saatlik arama hakkın doldu.'
    : kalan.saatlik <= 15 ? `Bu saat ${kalan.saatlik} arama hakkın kaldı.`
    : kalan.gunluk <= 30 ? `Bugün herkes için ${kalan.gunluk} arama kaldı.`
    : ''
}

// ------------------------------------------------------------------ arama

$('#arama-formu').addEventListener('submit', (olay) => { olay.preventDefault(); ara(false) })
$('#sorgu').addEventListener('keydown', (olay) => {
  if (olay.key === 'Enter' && !olay.shiftKey) { olay.preventDefault(); ara(false) }
})

let beklemeZamanlayicilari = []

function beklemeyiBaslat() {
  // Arşivde belge arayan hayalet: sessiz, döngüde. Hareket azaltma açıksa yalnızca ilk karesi görünür.
  const video = $('#bekleme-videosu')
  video.muted = true
  video.currentTime = 0
  if (!matchMedia('(prefers-reduced-motion: reduce)').matches) video.play?.().catch(() => {})
  const baslangic = performance.now()
  let yazi = 0
  $('#bekleme-yazisi').textContent = BEKLEME_YAZILARI[0]
  $('#bekleme-suresi').textContent = 'Bir arama birkaç saniye sürer.'
  $('#bekleme').hidden = false
  beklemeZamanlayicilari = [
    setInterval(() => {
      yazi = Math.min(yazi + 1, BEKLEME_YAZILARI.length - 1)
      $('#bekleme-yazisi').textContent = BEKLEME_YAZILARI[yazi]
    }, 2600),
    // Geçen süre görünür; beklenenden uzun sürünce takılmadığı söylenir.
    setInterval(() => {
      const saniye = Math.round((performance.now() - baslangic) / 1000)
      $('#bekleme-suresi').textContent = saniye < 8
        ? `${saniye} sn · bir arama birkaç saniye sürer.`
        : `${saniye} sn · biraz uzun sürdü, birazdan hazır.`
    }, 1000),
  ]
}

function beklemeyiBitir() {
  beklemeZamanlayicilari.forEach(clearInterval)
  beklemeZamanlayicilari = []
  $('#bekleme').hidden = true
  $('#bekleme-videosu').pause()
}

async function ara(ornektenMi) {
  const sorgu = $('#sorgu').value.trim()
  if (araniyor) return
  if (sorgu.length < 2) { $('#arama-hatasi').textContent = 'Biraz daha uzun bir şey yaz.'; return }
  araniyor = { baslangic: performance.now() }
  kaydet('arama_basladi', { uzunluk: sorgu.length, ornek: ornektenMi ? 1 : 0 })
  // İlk aramadan sonra arama alanı üste geçer, örnekler gizlenir; bekleme göstergesi görünür kalır.
  document.body.classList.replace('acilis', 'sonuc-modu')
  $('#sonuc-basligi').hidden = true
  $('#ara-dugmesi').disabled = true
  $('#arama-hatasi').textContent = ''
  $('#uyari').hidden = true
  $('#nezaket').hidden = true
  $('#katki-cagrisi').hidden = true
  $('#daha-dugmesi').hidden = true
  $('#ayrinti').hidden = true
  $('#ayrinti').open = false
  $('#sonuclar').replaceChildren()
  beklemeyiBaslat()
  const govde = { sorgu, kufursuz: $('#kufursuz').checked, tur: secilenTur() }
  const aramaNo = ++sonAramaNo
  sonOzel = null
  $('#sana-ozel').hidden = true
  $('#sonuc-duzeni').classList.remove('ozelli')
  // Arama sürerken arkada şablon aranır; uyan varsa sonuçların yanında hazır bir meme gösterilir.
  istek('/api/sana_ozel', { sorgu, kufursuz: govde.kufursuz }).then((v) => sanaOzelYaz(v, aramaNo)).catch(() => {})
  try {
    sonAramayaEkle(sorgu)
    const veri = await istek('/api/ara', govde)
    const bekleme = Math.round(performance.now() - araniyor.baslangic)
    araniyor = null
    beklemeyiBitir()
    sonSorguId = veri.sorgu_id
    if (veri.engel) {
      kaydet('arama_durduruldu', { sorgu_id: veri.sorgu_id, bekleme_ms: bekleme, tur: veri.engel.tur, oneri: veri.engel.oneri ? 1 : 0 })
      engeliYaz(veri.engel)
    } else {
      kaydet('sonuc_geldi', { sorgu_id: veri.sorgu_id, bekleme_ms: bekleme, sonuc_sayisi: veri.sonuclar.length })
      sonuclariYaz(veri, sorgu)
    }
    kalaniYaz(veri.kalan)
  } catch (hata) {
    const bekleme = Math.round(performance.now() - araniyor.baslangic)
    araniyor = null
    beklemeyiBitir()
    kaydet('arama_hatasi', { durum: hata.durum, bekleme_ms: bekleme })
    $('#arama-hatasi').textContent = hata.message
  } finally {
    $('#ara-dugmesi').disabled = false
  }
}

function sonuclariYaz(veri, sorgu) {
  if (veri.uyari) { $('#uyari').textContent = veri.uyari; $('#uyari').hidden = false }
  const kisa = sorgu.length > 60 ? `${sorgu.slice(0, 57)}…` : sorgu
  const baslik = $('#sonuc-basligi')
  baslik.textContent = veri.sonuclar.length
    ? `“${kisa}” için ${veri.sonuclar.length} meme`
    : `“${kisa}” için uygun meme bulunamadı`
  baslik.hidden = false
  $('#sonuclar').replaceChildren(...veri.sonuclar.map((sonuc, i) => sonucKarti(sonuc, i + 1, veri.sorgu_id)))
  sanaOzelYerlestir()
  sonucSayisi = veri.sonuclar.length
  sonBaslik = kisa
  $('#daha-dugmesi').hidden = !veri.daha_var
  $('#katki-cagrisi').hidden = false // aradığı meme yoksa yükleyebilsin
  ayrintiyiYaz(veri.ayrinti)
  baslik.focus() // ekran okuyucu ve klavye sonuçlardan başlar
}

// "Daha fazla göster": aynı aramanın sıradaki adayları; LLM'siz olduğu için anında gelir.
let sonucSayisi = 0
let sonBaslik = ''
$('#daha-dugmesi').addEventListener('click', async () => {
  const dugme = $('#daha-dugmesi')
  if (dugme.disabled || !sonSorguId) return
  dugme.disabled = true
  dugme.textContent = 'Yükleniyor…'
  try {
    const veri = await istek('/api/daha', { sorgu_id: sonSorguId })
    const ilk = sonucSayisi
    $('#sonuclar').append(...veri.sonuclar.map((sonuc, i) => sonucKarti(sonuc, ilk + i + 1, sonSorguId)))
    sonucSayisi += veri.sonuclar.length
    $('#sonuc-basligi').textContent = `“${sonBaslik}” için ${sonucSayisi} meme`
    kaydet('daha_fazla', { sorgu_id: sonSorguId, gelen: veri.sonuclar.length })
    dugme.hidden = !veri.daha_var
    document.querySelectorAll('#sonuclar li.sonuc')[ilk]?.querySelector('.gorsel-dugmesi')?.focus({ preventScroll: true })
  } catch (hata) {
    $('#arama-hatasi').textContent = hata.message
  } finally {
    dugme.disabled = false
    dugme.textContent = 'Daha fazla göster'
  }
})

// ------------------------------------------------------------------ filtreler ve son aramalar

function secilenTur() { return document.querySelector('input[name="tur"]:checked')?.value || 'hepsi' }

try {
  const kayitli = localStorage.getItem('memeTuru')
  const secenek = document.querySelector(`input[name="tur"][value="${kayitli}"]`)
  if (secenek) secenek.checked = true
} catch {}
document.querySelectorAll('input[name="tur"]').forEach((r) => r.addEventListener('change', () => {
  try { localStorage.setItem('memeTuru', secilenTur()) } catch {}
  kaydet('tur_filtresi', { tur: secilenTur() })
}))

// Son aramalar yalnızca bu tarayıcıda tutulur, sunucuya gitmez.
const SON_ARAMA_SAYISI = 5
function sonAramalar() {
  try { const l = JSON.parse(localStorage.getItem('sonAramalar') || '[]'); return Array.isArray(l) ? l.filter((x) => typeof x === 'string').slice(0, SON_ARAMA_SAYISI) : [] }
  catch { return [] }
}
function sonAramayaEkle(sorgu) {
  const liste = [sorgu, ...sonAramalar().filter((x) => x.toLocaleLowerCase('tr') !== sorgu.toLocaleLowerCase('tr'))].slice(0, SON_ARAMA_SAYISI)
  try { localStorage.setItem('sonAramalar', JSON.stringify(liste)) } catch {}
  sonAramalariYaz()
}
function sonAramalariYaz() {
  const liste = sonAramalar()
  $('#son-aramalar').hidden = !liste.length
  $('#son-liste').replaceChildren(...liste.map((metin) => {
    const dugme = oge('button', 'son-arama', metin.length > 48 ? `${metin.slice(0, 45)}…` : metin)
    dugme.type = 'button'
    dugme.title = metin
    dugme.dataset.izle = 'son-arama'
    dugme.addEventListener('click', () => { $('#sorgu').value = metin; kaydet('son_arama_secildi', {}); ara(false) })
    return dugme
  }))
}
$('#son-temizle').addEventListener('click', () => {
  try { localStorage.removeItem('sonAramalar') } catch {}
  sonAramalariYaz()
  $('#sorgu').focus()
})
sonAramalariYaz()

// Küfür filtresi tercihi tarayıcıda hatırlanır; varsayılan açık.
try { $('#kufursuz').checked = localStorage.getItem('kufursuz') !== 'hayir' } catch {}
$('#kufursuz').addEventListener('change', () => {
  try { localStorage.setItem('kufursuz', $('#kufursuz').checked ? 'evet' : 'hayir') } catch {}
  kaydet('kufur_filtresi', { acik: $('#kufursuz').checked ? 1 : 0 })
})

// Küfürlü arama yapılmaz: nazik bir rica ve varsa küfürsüz hâli gösterilir, ona dokununca o aranır.
// Tuna'ya hakarette yalnızca admin cevabı çıkar.
function engeliYaz(engel) {
  $('#nezaket').classList.toggle('admin', engel.tur === 'admin')
  $('#nezaket-mesaj').textContent = engel.mesaj
  $('#oneri').textContent = engel.oneri || ''
  $('#oneri-alani').hidden = !engel.oneri
  $('#nezaket').hidden = false
  $('#nezaket-mesaj').focus()
}

$('#oneri').addEventListener('click', () => {
  $('#sorgu').value = $('#oneri').textContent
  kaydet('nazik_oneri_secildi', { sorgu_id: sonSorguId })
  ara(false)
})

function sonucKarti(sonuc, sira, sorguId) {
  const kart = oge('li', 'sonuc')
  kart.dataset.izle = `sonuc-${sira}`

  const gorselDugmesi = oge('button', 'gorsel-dugmesi')
  gorselDugmesi.type = 'button'
  gorselDugmesi.dataset.izle = 'gorsel-buyut'
  gorselDugmesi.setAttribute('aria-label', `${sonuc.ad} görselini büyüt`)
  const kapak = `/gorsel/${encodeURIComponent(sonuc.meme_id)}`
  const siraIsareti = oge('span', 'sira', String(sira))
  siraIsareti.setAttribute('aria-hidden', 'true')
  const medya = oge('div', 'medya')
  if (sonuc.video) {
    // Video meme: kapak hemen görünür, video sessiz ve döngüde kendiliğinden oynar; ses sağ üstteki düğmeyle açılır.
    const video = videoOgesi(sonuc.meme_id, kapak, sonuc.ad)
    gorselDugmesi.setAttribute('aria-label', `${sonuc.ad} videosunu büyüt`)
    gorselDugmesi.append(video, siraIsareti)
    gorselDugmesi.addEventListener('click', () => buyut(kapak, sonuc.ad, sonuc.meme_id, sira, video))
    medya.append(gorselDugmesi, sesDugmesiYap(video, sonuc.meme_id, sira, sorguId))
  } else {
    const resim = document.createElement('img')
    resim.src = kapak
    resim.alt = sonuc.ad
    resim.loading = 'lazy'
    gorselDugmesi.append(resim, siraIsareti)
    gorselDugmesi.addEventListener('click', () => buyut(resim.src, sonuc.ad, sonuc.meme_id, sira))
    medya.append(gorselDugmesi)
  }

  // Hiyerarşi: ad → tepki → gerekçe
  const govde = oge('div', 'sonuc-govde')
  // Ad, meme'in kendi sayfasına (asıl kalite, kartın tamamı, benzerleri) yeni sekmede gider; sonuçlar kaybolmaz.
  const baslik = oge('h3')
  const sayfaBaglantisi = oge('a', 'meme-baglantisi', sonuc.ad)
  sayfaBaglantisi.href = `/meme/${encodeURIComponent(sonuc.meme_id)}`
  sayfaBaglantisi.target = '_blank'
  sayfaBaglantisi.rel = 'noopener'
  sayfaBaglantisi.dataset.izle = 'meme-sayfasi'
  baslik.append(sayfaBaglantisi)
  govde.append(baslik)
  if (sonuc.tepki) govde.append(oge('span', 'tepki', sonuc.tepki))
  govde.append(oge('p', 'neden', sonuc.neden))

  const eylemler = oge('div', 'kart-eylemleri')
  eylemler.append(paylasDugmesi(sonuc, sira, sorguId))
  if (!sonuc.video && kopyalanabilir()) eylemler.append(kopyalaDugmesi(sonuc, sira, sorguId))
  kart.append(medya, govde, eylemler)
  return kart
}

function ayrintiyiYaz(ayrinti) {
  if (!ayrinti) return
  const liste = $('#ayrinti-icerik')
  const satirlar = []
  if (ayrinti.anlasilan) satirlar.push(['Sistemin anladığı', ayrinti.anlasilan])
  if (ayrinti.router) satirlar.push(['Arama türü', `${ayrinti.router.mod === 'tarif' ? 'Görsel tarifi' : 'Durum'} (güven %${Math.round(ayrinti.router.guven * 100)})`])
  if (ayrinti.yollar && ayrinti.yollar.length > 1) satirlar.push(['Not', 'Emin olamadığı için iki türde de aradı'])
  if (ayrinti.tepkiler && ayrinti.tepkiler.length) satirlar.push(['Düşündüğü tepkiler', ayrinti.tepkiler.join(' · ')])
  satirlar.push(['Süre', `${ayrinti.sure_sn} saniye`])
  liste.replaceChildren(...satirlar.flatMap(([ad, deger]) => [oge('dt', '', ad), oge('dd', '', deger)]))
  $('#ayrinti').hidden = false
}

$('#ayrinti').addEventListener('toggle', () => { if ($('#ayrinti').open) kaydet('ayrinti_acildi', { sorgu_id: sonSorguId }) })

// ------------------------------------------------------------------ büyüteç

let buyutecVideosu = null
function buyut(kaynak, ad, memeId, sira, kucukVideo) {
  const buyutec = $('#buyutec')
  const resim = buyutec.querySelector('img')
  buyutec.querySelector('video')?.remove()
  if (kucukVideo) {
    // Büyüteçte video oynatıcı denetimleriyle açılır; sesi sonuçtaki videonun ses ayarını izler.
    const video = videoOgesi(memeId, kaynak, ad)
    video.controls = true
    video.muted = kucukVideo.muted
    video.addEventListener('click', (olay) => olay.stopPropagation())
    resim.hidden = true
    buyutec.prepend(video)
    kucukVideo.pause() // iki ses üst üste binmesin; büyüteç kapanınca kaldığı yerden sürer
    buyutecVideosu = kucukVideo
  } else {
    resim.hidden = false
    resim.src = kaynak
    resim.alt = ad
  }
  buyutec.hidden = false
  kaydet('gorsel_buyutuldu', { sorgu_id: sonSorguId, meme_id: memeId, sira })
}

function buyuteciKapat() {
  $('#buyutec').hidden = true
  $('#buyutec').querySelector('video')?.remove()
  buyutecVideosu?.play?.().catch(() => {})
  buyutecVideosu = null
}
$('#buyutec').addEventListener('click', buyuteciKapat)
addEventListener('keydown', (olay) => { if (olay.key === 'Escape' && !$('#buyutec').hidden) buyuteciKapat() })

basla()
