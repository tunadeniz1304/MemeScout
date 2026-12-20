// MemeScout meme sayfası: kartın metni sunucuda yazılır; bu betik kimliği alır, medyayı (asıl kalite), paylaş /
// kopyala / indir düğmelerini yükler. Bütün metinler textContent ile yazılır.
'use strict'

sayfa.ekran = () => 'meme'
const MEME_ID = document.body.dataset.meme
const VIDEO = document.body.dataset.video === '1'
const AD = document.querySelector('h1').textContent
const SABLON = document.body.dataset.sablon === '1'

async function basla() {
  try {
    await kimlikAl()
  } catch (hata) {
    $('#acilis-hatasi').textContent = hata.message
    return
  }
  medyayiYaz()
  eylemleriYaz()
  if (SABLON) ureticiyiAc()
  kaydet('meme_sayfasi_acildi', { meme_id: MEME_ID })
}

function medyayiYaz() {
  const kutu = $('#meme-medya')
  const kapak = `/gorsel/${encodeURIComponent(MEME_ID)}`
  const asil = `${kapak}/asil`
  if (VIDEO) {
    // Sayfada asıl kalite oynar; sessiz başlar, ses sağ üstteki düğmeyle ya da oynatıcıdan açılır.
    const video = videoOgesi(MEME_ID, kapak, AD)
    video.src = asil
    video.controls = true
    kutu.append(video, sesDugmesiYap(video, MEME_ID, 0))
  } else {
    const resim = document.createElement('img')
    resim.src = asil
    resim.alt = AD
    kutu.append(resim)
  }
}

function eylemleriYaz() {
  const sonuc = { meme_id: MEME_ID, ad: AD, video: VIDEO }
  const eylemler = $('#meme-eylemleri')
  eylemler.append(paylasDugmesi(sonuc, 0, null))
  if (!VIDEO && kopyalanabilir()) eylemler.append(kopyalaDugmesi(sonuc, 0, null))
  const indir = oge('a', 'kart-eylem')
  indir.href = `/gorsel/${encodeURIComponent(MEME_ID)}/asil`
  indir.download = ''
  indir.dataset.izle = 'indir'
  indir.append(simge('M12 3v12M7 10l5 5 5-5M5 21h14'), oge('span', '', 'İndir'))
  indir.addEventListener('click', () => kaydet('indir', { meme_id: MEME_ID }))
  eylemler.append(indir)
}

// --- şablondan meme üretme --------------------------------------------------------------

let sonUretim = null

function ureticiyiAc() {
  $('#uretici').hidden = false
  $('#uretici-formu').addEventListener('submit', (olay) => { olay.preventDefault(); uret() })
  $('#uretici-durum').addEventListener('keydown', (olay) => {
    if (olay.key === 'Enter' && !olay.shiftKey) { olay.preventDefault(); uret() }
  })
}

function kufursuzMu() {
  try { return localStorage.getItem('kufursuz') !== 'hayir' } catch { return true }
}

async function uret(kutular) {
  const dugme = $('#uretici-dugmesi')
  const durum = $('#uretici-durum').value.trim()
  if (!kutular && durum.length < 3) { $('#uretici-hatasi').textContent = 'Durumunu biraz daha anlat.'; return }
  dugme.disabled = true
  dugme.textContent = kutular ? 'Basılıyor…' : 'Yazılıyor…'
  $('#uretici-hatasi').textContent = ''
  try {
    const veri = await istek('/api/uret', { sablon_id: MEME_ID, durum, kutular, kufursuz: kufursuzMu() })
    if (veri.uymadi) {
      $('#uretici-hatasi').textContent = 'Bu durum bu şablona pek uymadı; başka bir şablon dene ya da durumu farklı anlat.'
      kaydet('uretim_uymadi', { meme_id: MEME_ID })
      return
    }
    sonUretim = veri
    uretimiYaz(veri)
    kaydet(kutular ? 'uretim_duzeltildi' : 'uretim_yapildi', { meme_id: MEME_ID })
  } catch (hata) {
    $('#uretici-hatasi').textContent = hata.message
  } finally {
    dugme.disabled = false
    dugme.textContent = 'Oluştur'
  }
}

function uretimiYaz(veri) {
  $('#uretim').hidden = false
  $('#uretim-gorseli').src = veri.gorsel
  const kutular = $('#uretim-kutulari')
  kutular.replaceChildren(...veri.kutular.map((b, i) => {
    const etiket = oge('label', 'uretim-kutusu')
    etiket.append(oge('span', '', `${b.no}. kutu (${b.konum})`))
    const girdi = document.createElement('input')
    girdi.type = 'text'
    girdi.maxLength = 120
    girdi.value = veri.yazilar[i] || ''
    etiket.append(girdi)
    return etiket
  }))
  const guncelle = oge('button', 'dugme', 'Yazıları güncelle')
  guncelle.type = 'button'
  guncelle.dataset.izle = 'uretim-guncelle'
  guncelle.addEventListener('click', () => uret([...kutular.querySelectorAll('input')].map((g) => g.value)))
  kutular.append(guncelle)
  $('#uretim-eylemleri').replaceChildren(...uretimEylemleri(veri.gorsel, `memescout-${MEME_ID}`, AD))
  $('#uretim').scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'nearest' })
}

basla()
