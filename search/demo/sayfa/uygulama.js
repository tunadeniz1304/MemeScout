// MemeScout arama sayfası. Olay kaydı, sunucu isteği ve dinamik ikon ortak.js'tedir. Sunucudan ve modelden gelen
// bütün metinler textContent ile yazılır; sayfaya hiçbir zaman HTML olarak eklenmez.
'use strict'

const BEKLEME_YAZILARI = [
  'Ne demek istediğini anlamaya çalışıyorum…',
  'Havuzdaki meme\'ler arasında benzer durumlara bakıyorum…',
  'Adayları karşılaştırıyorum…',
  'En uygun 5 meme’i seçiyorum…',
]

let sonSorguId = null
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
  $('#sorgu').focus()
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
  const serit = $('#serit')
  const secilen = [...onizleme].sort(() => Math.random() - 0.5).slice(0, 8)
  serit.replaceChildren(...secilen.map((id) => {
    const resim = document.createElement('img')
    resim.src = `/gorsel/${encodeURIComponent(id)}`
    resim.alt = ''
    return resim
  }))
  const resimler = [...serit.children]
  const baslangic = performance.now()
  let yazi = 0
  $('#bekleme-yazisi').textContent = BEKLEME_YAZILARI[0]
  $('#bekleme-suresi').textContent = 'Bir arama 10-20 saniye sürebilir.'
  $('#bekleme').hidden = false
  // Vurgu meme'ler arasında dolaşır, arada biri yeni bir meme'le değişir: "arasından seçiyor" görünümü.
  beklemeZamanlayicilari = [
    setInterval(() => {
      resimler.forEach((r) => r.classList.remove('secili'))
      if (resimler.length) resimler[Math.floor(Math.random() * resimler.length)].classList.add('secili')
    }, 450),
    setInterval(() => {
      if (!resimler.length || onizleme.length <= resimler.length) return
      const yeni = onizleme[Math.floor(Math.random() * onizleme.length)]
      resimler[Math.floor(Math.random() * resimler.length)].src = `/gorsel/${encodeURIComponent(yeni)}`
    }, 1300),
    setInterval(() => {
      yazi = Math.min(yazi + 1, BEKLEME_YAZILARI.length - 1)
      $('#bekleme-yazisi').textContent = BEKLEME_YAZILARI[yazi]
    }, 2600),
    // Geçen süre görünür; beklenenden uzun sürünce takılmadığı söylenir.
    setInterval(() => {
      const saniye = Math.round((performance.now() - baslangic) / 1000)
      $('#bekleme-suresi').textContent = saniye < 15
        ? `${saniye} sn · bir arama 10-20 saniye sürebilir.`
        : `${saniye} sn · biraz uzun sürdü, birazdan hazır.`
    }, 1000),
  ]
}

function beklemeyiBitir() {
  beklemeZamanlayicilari.forEach(clearInterval)
  beklemeZamanlayicilari = []
  $('#bekleme').hidden = true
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
  try {
    const veri = await istek('/api/ara', { sorgu, kufursuz: $('#kufursuz').checked })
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
    $('#sonuclar').children[ilk]?.querySelector('.gorsel-dugmesi')?.focus({ preventScroll: true })
  } catch (hata) {
    $('#arama-hatasi').textContent = hata.message
  } finally {
    dugme.disabled = false
    dugme.textContent = 'Daha fazla göster'
  }
})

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

function oge(etiket, sinif, metin) {
  const e = document.createElement(etiket)
  if (sinif) e.className = sinif
  if (metin !== undefined) e.textContent = metin
  return e
}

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
    medya.append(gorselDugmesi, sesDugmesiYap(video, sonuc.meme_id, sira))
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
  govde.append(oge('h3', '', sonuc.ad))
  if (sonuc.tepki) govde.append(oge('span', 'tepki', sonuc.tepki))
  govde.append(oge('p', 'neden', sonuc.neden))

  kart.append(medya, govde, paylasDugmesi(sonuc, sira, sorguId))
  return kart
}

// ------------------------------------------------------------------ paylaşma

// Telefonda paylaşım menüsü açılır (WhatsApp, Instagram, Telegram…); meme'in kendisi dosya olarak gider.
// Dosya paylaşamayan tarayıcıda (çoğu masaüstü) meme indirilir, kullanıcı istediği yere kendisi yükler.
function paylasDugmesi(sonuc, sira, sorguId) {
  const dugme = oge('button', 'paylas')
  dugme.type = 'button'
  dugme.dataset.izle = 'paylas'
  dugme.setAttribute('aria-label', `${sonuc.ad} meme'ini paylaş`)
  const ns = 'http://www.w3.org/2000/svg'
  const simge = document.createElementNS(ns, 'svg')
  simge.setAttribute('viewBox', '0 0 24 24'); simge.setAttribute('aria-hidden', 'true')
  const yol = document.createElementNS(ns, 'path')
  yol.setAttribute('d', 'M12 3v12M7 8l5-5 5 5M5 13v6a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-6')
  simge.append(yol)
  const yazi = oge('span', '', 'Paylaş')
  dugme.append(simge, yazi)
  dugme.addEventListener('click', async () => {
    if (dugme.disabled) return
    dugme.disabled = true; yazi.textContent = 'Hazırlanıyor…'
    let sonucu = 'hata'
    try {
      const adres = `/gorsel/${encodeURIComponent(sonuc.meme_id)}${sonuc.video ? '/video' : ''}`
      const yanit = await fetch(adres, { credentials: 'same-origin' })
      if (!yanit.ok) throw new Error(String(yanit.status))
      const blob = await yanit.blob()
      const uzanti = sonuc.video ? 'mp4' : ({ 'image/png': 'png', 'image/webp': 'webp', 'image/gif': 'gif' }[blob.type] || 'jpg')
      const dosya = new File([blob], `${sonuc.meme_id}.${uzanti}`, { type: blob.type || (sonuc.video ? 'video/mp4' : 'image/jpeg') })
      if (navigator.canShare && navigator.canShare({ files: [dosya] })) {
        try { await navigator.share({ files: [dosya], title: sonuc.ad }); sonucu = 'paylasildi' }
        catch (hata) { sonucu = hata && hata.name === 'AbortError' ? 'vazgecildi' : 'hata' }
      } else {
        const baglanti = document.createElement('a')
        baglanti.href = URL.createObjectURL(dosya); baglanti.download = dosya.name
        document.body.append(baglanti); baglanti.click(); baglanti.remove()
        setTimeout(() => URL.revokeObjectURL(baglanti.href), 10000)
        sonucu = 'indirildi'
      }
    } catch { sonucu = 'hata' }
    yazi.textContent = { paylasildi: 'Paylaşıldı', indirildi: 'İndirildi', vazgecildi: 'Paylaş', hata: 'Olmadı, tekrar dene' }[sonucu]
    dugme.disabled = false
    if (sonucu !== 'vazgecildi') setTimeout(() => { yazi.textContent = 'Paylaş' }, 2500)
    kaydet('paylas', { sorgu_id: sorguId, meme_id: sonuc.meme_id, sira, sonuc: sonucu })
  })
  return dugme
}

// ------------------------------------------------------------------ video

function videoOgesi(memeId, kapak, ad) {
  const video = document.createElement('video')
  video.src = `/gorsel/${encodeURIComponent(memeId)}/video`
  video.poster = kapak
  video.muted = true
  video.defaultMuted = true
  video.loop = true
  video.autoplay = true
  video.playsInline = true
  video.preload = 'auto'
  video.setAttribute('aria-label', ad)
  video.play?.().catch(() => {})
  return video
}

// Aynı anda yalnızca bir videonun sesi açık olur; sayfa arka plana geçince videolar durur.
let sesliVideo = null
function sesDugmesiYap(video, memeId, sira) {
  const dugme = oge('button', 'ses-dugmesi')
  dugme.type = 'button'
  dugme.dataset.izle = 'video-ses'
  const yaz = () => {
    dugme.textContent = video.muted ? '🔇' : '🔊'
    dugme.setAttribute('aria-label', video.muted ? 'Sesi aç' : 'Sesi kapat')
    dugme.title = video.muted ? 'Sesi aç' : 'Sesi kapat'
    dugme.setAttribute('aria-pressed', String(!video.muted))
  }
  dugme.addEventListener('click', () => {
    if (video.muted && sesliVideo && sesliVideo !== video) { sesliVideo.muted = true; sesliVideo.dispatchEvent(new Event('volumechange')) }
    video.muted = !video.muted
    sesliVideo = video.muted ? null : video
    video.play?.().catch(() => {})
    kaydet('video_ses', { sorgu_id: sonSorguId, meme_id: memeId, sira, acik: !video.muted })
  })
  video.addEventListener('volumechange', yaz)
  yaz()
  return dugme
}

document.addEventListener('visibilitychange', () => {
  document.querySelectorAll('video').forEach((v) => { if (document.hidden) v.pause(); else if (!v.closest('[hidden]')) v.play?.().catch(() => {}) })
})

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
