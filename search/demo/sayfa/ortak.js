// MemeScout arama denemesinin iki sayfasında (arama ve meme ekleme) ortak olanlar: olay kaydı, sunucu isteği ve
// dinamik ikon. Sunucudan gelen bütün metinler textContent ile yazılır; sayfaya hiçbir zaman HTML olarak eklenmez.
'use strict'

const $ = (secici) => document.querySelector(secici)
const ETKILESIMLI = 'button, a, input, textarea, select, summary, label, [role="button"]'
const acilis = performance.now()
let enDerinKaydirma = 0
// Her sayfa kendi ekran adını ve sayfadan ayrılırken eklenecek olayları buraya yazar.
const sayfa = { ekran: () => 'sayfa', ayrilirken: () => {} }

// ------------------------------------------------------------------ kayıt

const kuyruk = []

function kaydet(tur, ayrinti = {}) {
  // oturum: gözcünün bu açılışa verdiği numara; raporda açılışın bütün kayıtları birlikte görünür
  kuyruk.push({ tur, zaman: new Date().toISOString(), ekran: sayfa.ekran(), oturum: window.gozcuOturumu, ...ayrinti })
  if (kuyruk.length >= 25) gonder()
}

function gonder(cikista = false) {
  if (!kuyruk.length) return
  const parti = kuyruk.splice(0, 200)
  const govde = JSON.stringify(parti)
  if (cikista && navigator.sendBeacon) {
    navigator.sendBeacon('/api/olay', new Blob([govde], { type: 'application/json' }))
    return
  }
  // Sunucu yenilenirken gönderilemeyen olaylar kuyruğa geri döner; sunucu açılınca gider.
  const geriKoy = () => { kuyruk.unshift(...parti); kuyruk.splice(300) }
  fetch('/api/olay', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: govde, keepalive: true })
    .then((yanit) => { if (yanit.status >= 500) geriKoy() })
    .catch(geriKoy)
}

function hedefAdi(eleman) {
  const izli = eleman.closest('[data-izle]')
  if (izli) return izli.dataset.izle
  const sinif = eleman.classList[0] ? `.${eleman.classList[0]}` : ''
  return `${eleman.tagName.toLowerCase()}${eleman.id ? `#${eleman.id}` : ''}${sinif}`
}

let sonTiklamalar = []
document.addEventListener('click', (olay) => {
  if (!(olay.target instanceof Element)) return
  const etkilesimli = olay.target.closest(ETKILESIMLI) ? 1 : 0
  const hedef = hedefAdi(olay.target)
  kaydet('tiklama', {
    hedef, etkilesimli,
    x: Math.round((olay.clientX / innerWidth) * 100), y: Math.round((olay.clientY / innerHeight) * 100),
  })
  // Sinirli tıklama: 0.7 saniye içinde aynı yere üç tıklama
  const an = performance.now()
  sonTiklamalar = sonTiklamalar.filter((t) => an - t.an < 700 && Math.hypot(t.x - olay.clientX, t.y - olay.clientY) < 30)
  sonTiklamalar.push({ an, x: olay.clientX, y: olay.clientY })
  if (sonTiklamalar.length === 3) kaydet('sinirli_tiklama', { hedef, etkilesimli })
}, true)

addEventListener('scroll', () => {
  const yukseklik = document.documentElement.scrollHeight - innerHeight
  if (yukseklik > 0) enDerinKaydirma = Math.max(enDerinKaydirma, Math.round((scrollY / yukseklik) * 100))
}, { passive: true })

function ayrilirken() {
  sayfa.ayrilirken()
  kaydet('sayfadan_ayrildi', { sayfada_ms: Math.round(performance.now() - acilis), en_derin_kaydirma: enDerinKaydirma })
  gonder(true)
}
addEventListener('pagehide', ayrilirken)
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'hidden') { kaydet('sayfa_gizlendi'); gonder(true) }
  else kaydet('sayfaya_donuldu')
})
setInterval(gonder, 5000)

// ------------------------------------------------------------------ sunucu

// Gövde bir görselse (Blob) olduğu gibi, değilse JSON olarak gönderilir.
async function istek(yol, govde) {
  const ayarlar = govde === undefined ? {}
    : govde instanceof Blob ? { method: 'POST', headers: { 'Content-Type': govde.type }, body: govde }
    : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(govde) }
  let yanit
  try {
    yanit = await fetch(yol, ayarlar)
  } catch {
    throw Object.assign(new Error('Sunucuya ulaşılamadı. İnternet bağlantını kontrol edip yeniden dene.'), { durum: 0 })
  }
  const veri = await yanit.json().catch(() => ({}))
  if (!yanit.ok) {
    // Sunucu kapalıyken yanıtı Vercel ya da Cloudflare verir; JSON değildir, içinde bizim mesajımız yoktur.
    const mesaj = veri.hata || (yanit.status >= 500 ? 'Sunucuya şu an ulaşılamıyor; biraz sonra yeniden dene.' : 'Bir şeyler ters gitti; yeniden dene.')
    throw Object.assign(new Error(mesaj), { durum: yanit.status, veri })
  }
  return veri
}

// ------------------------------------------------------------------ açılış

// Sayfa Vercel'den gelir, arama sunucusu ise bu bilgisayardadır. Sunucu yeniden başlarken (yarım dakika kadar) ya da
// bağlantı kısa süre koptuğunda kimlik isteği başarısız olur: sayfa bunu yazar ve sunucu açılınca kendiliğinden devam
// eder. Her başarısız deneme kayda girer; "giremiyorum" diyenin ne yaşadığı görülsün diye.
const YENIDEN_DENEME_MS = 4000
const EN_UZUN_BEKLEME_MS = 3 * 60 * 1000

async function kimlikAl() {
  const bas = performance.now()
  for (let deneme = 1; ; deneme++) {
    try {
      const ben = await istek('/api/ben')
      $('#acilis-durumu').hidden = true
      if (deneme > 1) kaydet('acilis_duzeldi', { deneme, bekleme_ms: Math.round(performance.now() - bas) })
      return ben
    } catch (hata) {
      if (deneme <= 3 || deneme % 10 === 0) kaydet('acilis_hatasi', { durum: hata.durum, deneme })
      const gecici = hata.durum === 0 || hata.durum >= 500
      if (!gecici || performance.now() - bas > EN_UZUN_BEKLEME_MS) {
        $('#acilis-durumu').hidden = true
        throw hata
      }
      $('#acilis-durumu').textContent = 'Sunucu birkaç saniyeliğine yenileniyor; açılınca sayfa kendiliğinden devam edecek.'
      await new Promise((coz) => setTimeout(coz, YENIDEN_DENEME_MS))
    }
  }
}

// ------------------------------------------------------------------ dinamik ikon

// Havuzdaki meme'ler ikonlarda sırayla değişir; büyüteç CSS ile gezer. Hareket azaltma açıksa ilk meme'de durur.
function ikonuBaslat(idler) {
  const ikonlar = [...document.querySelectorAll('.ikon')].map((ikon) => [
    [...ikon.querySelectorAll('.ikon-kare img')], [...ikon.querySelectorAll('.mercek-ic img')],
  ])
  if (!ikonlar.length || !idler.length) return
  let sira = 0
  let etkin = 1
  const goster = (id) => {
    const kaynak = `/gorsel/${encodeURIComponent(id)}`
    const onYukleme = new Image()
    onYukleme.onload = () => {
      etkin = 1 - etkin
      for (const katmanlar of ikonlar) {
        for (const [a, b] of katmanlar.map((k) => [k[etkin], k[1 - etkin]])) {
          a.src = kaynak
          a.classList.remove('onceki')
          a.classList.add('etkin')
          b.classList.replace('etkin', 'onceki')
        }
      }
      const eski = 1 - etkin
      setTimeout(() => ikonlar.forEach((katmanlar) => katmanlar.forEach((k) => k[eski].classList.remove('onceki'))), 700)
    }
    onYukleme.src = kaynak
  }
  goster(idler[0])
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) return
  setInterval(() => { sira = (sira + 1) % idler.length; goster(idler[sira]) }, 2800)
}
