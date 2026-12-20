// MemeScout meme sayfası: kartın metni sunucuda yazılır; bu betik kimliği alır, medyayı (asıl kalite), paylaş /
// kopyala / indir düğmelerini ve benzer meme'leri yükler. Bütün metinler textContent ile yazılır.
'use strict'

sayfa.ekran = () => 'meme'
const MEME_ID = document.body.dataset.meme
const VIDEO = document.body.dataset.video === '1'
const AD = document.querySelector('h1').textContent

async function basla() {
  try {
    await kimlikAl()
  } catch (hata) {
    $('#acilis-hatasi').textContent = hata.message
    return
  }
  medyayiYaz()
  eylemleriYaz()
  benzerleriYaz()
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

async function benzerleriYaz() {
  let kufursuz = 1
  try { kufursuz = localStorage.getItem('kufursuz') === 'hayir' ? 0 : 1 } catch {}
  try {
    const veri = await istek(`/api/benzer/${encodeURIComponent(MEME_ID)}?kufursuz=${kufursuz}`)
    $('#benzer-izgara').replaceChildren(...veri.sonuclar.map((s) => {
      const li = oge('li')
      const a = oge('a', 'benzer')
      a.href = `/meme/${encodeURIComponent(s.meme_id)}`
      a.dataset.izle = 'benzer-meme'
      const resim = document.createElement('img')
      resim.src = `/gorsel/${encodeURIComponent(s.meme_id)}`
      resim.alt = ''
      resim.loading = 'lazy'
      a.append(resim, oge('span', '', s.ad))
      if (s.video) a.append(oge('span', 'video-isareti', '▶ video'))
      li.append(a)
      return li
    }))
  } catch {
    $('#benzer-izgara').replaceChildren(oge('li', 'soluk', 'Benzer meme\'ler şu an yüklenemedi.'))
  }
}

basla()
