// MemeScout meme sayfası: kartın metni sunucuda yazılır; bu betik kimliği alır, medyayı (asıl kalite), paylaş /
// kopyala / indir düğmelerini yükler. Bütün metinler textContent ile yazılır.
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

basla()
