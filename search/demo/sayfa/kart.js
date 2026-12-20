// MemeScout: arama sayfası ile meme sayfasının ortak kart parçaları (video, ses, paylaşma, kopyalama).
// ortak.js'ten sonra yüklenir. Bütün metinler textContent ile yazılır.
'use strict'

function oge(etiket, sinif, metin) {
  const e = document.createElement(etiket)
  if (sinif) e.className = sinif
  if (metin !== undefined) e.textContent = metin
  return e
}

// ------------------------------------------------------------------ paylaşma

// Telefonda paylaşım menüsü açılır (WhatsApp, Instagram, Telegram…); meme'in kendisi dosya olarak gider.
// Dosya paylaşamayan tarayıcıda (çoğu masaüstü) meme indirilir, kullanıcı istediği yere kendisi yükler.
function paylasDugmesi(sonuc, sira, sorguId) {
  const dugme = oge('button', 'kart-eylem paylas')
  dugme.type = 'button'
  dugme.dataset.izle = 'paylas'
  dugme.setAttribute('aria-label', `${sonuc.ad} meme'ini paylaş`)
  const yazi = oge('span', '', 'Paylaş')
  dugme.append(simge('M12 3v12M7 8l5-5 5 5M5 13v6a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-6'), yazi)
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

// ------------------------------------------------------------------ panoya kopyalama

// Resim meme'i panoya PNG olarak kopyalanır (tarayıcılar panoda yalnızca PNG'yi kabul eder); WhatsApp Web'e,
// Discord'a ya da Telegram'a doğrudan yapıştırılabilir. Video panoya kopyalanamaz; video için düğme gösterilmez.
function kopyalanabilir() {
  return !!(navigator.clipboard && window.ClipboardItem && navigator.clipboard.write)
}

function kopyalaDugmesi(sonuc, sira, sorguId) {
  const dugme = oge('button', 'kart-eylem')
  dugme.type = 'button'
  dugme.dataset.izle = 'kopyala'
  dugme.setAttribute('aria-label', `${sonuc.ad} meme'ini panoya kopyala`)
  const yazi = oge('span', '', 'Kopyala')
  dugme.append(simge('M9 9h10v10H9zM5 15V5h10'), yazi)
  dugme.addEventListener('click', async () => {
    if (dugme.disabled) return
    dugme.disabled = true
    let sonucu = 'hata'
    try {
      // Pano izni tıklamayla aynı anda istenmeli; PNG'ye çevirme işi söz (promise) olarak verilir.
      const png = fetch(`/gorsel/${encodeURIComponent(sonuc.meme_id)}`, { credentials: 'same-origin' })
        .then((y) => { if (!y.ok) throw new Error(String(y.status)); return y.blob() })
        .then(pngYap)
      await navigator.clipboard.write([new ClipboardItem({ 'image/png': png })])
      sonucu = 'kopyalandi'
    } catch {
      // Tarayıcı pano iznini vermediyse meme indirilir; kullanıcı yine istediği yere yükleyebilir.
      try { await indir(`/gorsel/${encodeURIComponent(sonuc.meme_id)}`, sonuc.meme_id); sonucu = 'indirildi' } catch { sonucu = 'hata' }
    }
    yazi.textContent = { kopyalandi: 'Kopyalandı', indirildi: 'İndirildi', hata: 'Olmadı' }[sonucu]
    dugme.disabled = false
    setTimeout(() => { yazi.textContent = 'Kopyala' }, 2500)
    kaydet('kopyala', { sorgu_id: sorguId, meme_id: sonuc.meme_id, sira, sonuc: sonucu })
  })
  return dugme
}

// Hazır bir dosyayı (ör. üretilen meme) paylaşır; telefonda paylaşım menüsü, masaüstünde indirme. Sonucu döndürür.
async function dosyaPaylas(adres, ad, baslik) {
  const yanit = await fetch(adres, { credentials: 'same-origin' })
  if (!yanit.ok) throw new Error(String(yanit.status))
  const blob = await yanit.blob()
  const dosya = new File([blob], `${ad}.webp`, { type: blob.type || 'image/webp' })
  if (navigator.canShare && navigator.canShare({ files: [dosya] })) {
    try { await navigator.share({ files: [dosya], title: baslik }); return 'paylasildi' }
    catch (hata) { return hata && hata.name === 'AbortError' ? 'vazgecildi' : 'hata' }
  }
  await indir(adres, ad)
  return 'indirildi'
}

function uretimEylemleri(adres, ad, baslik) {
  const paylas = oge('button', 'kart-eylem')
  paylas.type = 'button'
  paylas.dataset.izle = 'uretim-paylas'
  paylas.setAttribute('aria-label', `${baslik} meme'ini paylaş`)
  paylas.title = 'Paylaş'
  const yazi = oge('span', '', 'Paylaş')
  paylas.append(simge('M12 3v12M7 8l5-5 5 5M5 13v6a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-6'), yazi)
  paylas.addEventListener('click', async () => {
    paylas.disabled = true
    const sonuc = await dosyaPaylas(adres, ad, baslik).catch(() => 'hata')
    yazi.textContent = { paylasildi: 'Paylaşıldı', indirildi: 'İndirildi', vazgecildi: 'Paylaş', hata: 'Olmadı' }[sonuc]
    paylas.disabled = false
    setTimeout(() => { yazi.textContent = 'Paylaş' }, 2500)
    kaydet('uretim_paylas', { sonuc })
  })
  const indirme = oge('a', 'kart-eylem')
  indirme.href = adres
  indirme.download = `${ad}.webp`
  indirme.dataset.izle = 'uretim-indir'
  indirme.setAttribute('aria-label', `${baslik} meme'ini indir`)
  indirme.title = 'İndir'
  indirme.append(simge('M12 3v12M7 10l5 5 5-5M5 21h14'), oge('span', '', 'İndir'))
  return [paylas, indirme]
}

async function indir(adres, ad) {
  const yanit = await fetch(adres, { credentials: 'same-origin' })
  if (!yanit.ok) throw new Error(String(yanit.status))
  const blob = await yanit.blob()
  const uzanti = ({ 'image/png': 'png', 'image/webp': 'webp', 'image/gif': 'gif', 'video/mp4': 'mp4' }[blob.type] || 'jpg')
  const baglanti = document.createElement('a')
  baglanti.href = URL.createObjectURL(blob)
  baglanti.download = `${ad}.${uzanti}`
  document.body.append(baglanti); baglanti.click(); baglanti.remove()
  setTimeout(() => URL.revokeObjectURL(baglanti.href), 10000)
}

async function pngYap(blob) {
  if (blob.type === 'image/png') return blob
  const resim = await createImageBitmap(blob)
  const tuval = document.createElement('canvas')
  tuval.width = resim.width; tuval.height = resim.height
  tuval.getContext('2d').drawImage(resim, 0, 0)
  return new Promise((coz, red) => tuval.toBlob((b) => (b ? coz(b) : red(new Error('png'))), 'image/png'))
}

function simge(yolVerisi) {
  const ns = 'http://www.w3.org/2000/svg'
  const svg = document.createElementNS(ns, 'svg')
  svg.setAttribute('viewBox', '0 0 24 24'); svg.setAttribute('aria-hidden', 'true')
  const yol = document.createElementNS(ns, 'path')
  yol.setAttribute('d', yolVerisi)
  svg.append(yol)
  return svg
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
function sesDugmesiYap(video, memeId, sira, sorguId = null) {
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
    kaydet('video_ses', { sorgu_id: sorguId, meme_id: memeId, sira, acik: !video.muted })
  })
  video.addEventListener('volumechange', yaz)
  yaz()
  return dugme
}

document.addEventListener('visibilitychange', () => {
  document.querySelectorAll('video').forEach((v) => { if (document.hidden) v.pause(); else if (!v.closest('[hidden]')) v.play?.().catch(() => {}) })
})

