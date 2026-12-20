// MemeScout meme ekleme sayfası: ziyaretçi bir sonraki sürümde görmek istediği meme görsellerini yükler.
// Görseller göndermeden önce tarayıcıda küçültülür (en uzun kenar 1600 piksel) ve tek tek, sırayla gönderilir.
// Sunucu her görseli yeniden doğrular; buradaki denetimler yalnızca kullanıcıyı erkenden uyarmak içindir.
'use strict'

const EN_UZUN_KENAR = 1600
const ONIZLEME_KENARI = 240
const EN_KUCUK_PIKSEL = 200 * 200
const TURLER = ['image/jpeg', 'image/png', 'image/webp']
const DURUM_YAZILARI = {
  hazirlaniyor: 'Hazırlanıyor…', hazir: 'Hazır', yukleniyor: 'Gönderiliyor…', yuklendi: 'Yüklendi',
  hata: 'Yüklenemedi', acilamadi: 'Açılamadı',
}

let sinir = { tek_seferde: 50, gunluk: 150, kalan: 0, acik: false }
const secilenler = [] // { no, ad, dosya, durum, onizleme, yuklenecek, mesaj, oge }
let siradaki = 1
let yukleniyor = false

sayfa.ekran = () => (yukleniyor ? 'katki-yukleme' : !$('#bitti').hidden ? 'katki-bitti' : secilenler.length ? 'katki-secim' : 'katki')
sayfa.ayrilirken = () => {
  if (yukleniyor) kaydet('yuklemeden_ayrildi', { bekleyen: secilenler.filter((k) => ['hazir', 'yukleniyor'].includes(k.durum)).length })
}

// ------------------------------------------------------------------ açılış ve sınırlar

async function basla() {
  kaydet('sayfa_acildi', { sayfa: 'katki', genislik: innerWidth, yukseklik: innerHeight, dokunmatik: matchMedia('(pointer: coarse)').matches ? 1 : 0 })
  try {
    const ben = await kimlikAl()
    ikonuBaslat(ben.onizleme || [])
    $('#katki').hidden = false
    sinirlariYaz(ben.katki)
  } catch (hata) {
    $('#acilis-hatasi').textContent = hata.message
  }
}

// Kişi sınırları sayfada hep yazılıdır; kalan hak her yüklemeden sonra güncellenir.
function sinirlariYaz(yeni) {
  if (yeni) sinir = yeni
  const kapali = !sinir.acik
  $('#kapali').textContent = kapali ? 'Şimdilik yeterince meme geldi, teşekkürler! Yükleme kapandı.' : ''
  $('#kapali').hidden = !kapali
  $('#katki-sinirlari').textContent = kapali ? ''
    : `Tek seferde en fazla ${sinir.tek_seferde}, günde en fazla ${sinir.gunluk} görsel yükleyebilirsin. `
      + (sinir.kalan > 0 ? `Bugün ${sinir.kalan} hakkın kaldı.` : 'Bugünkü hakkın doldu; yarın yeniden yükleyebilirsin.')
  guncelle()
}

// Bu seçimde en fazla kaç görsel daha alınabilir: tek seferlik sınır ve bugünkü kalan hak
function bosYer() {
  const bekleyen = secilenler.filter((k) => k.durum !== 'yuklendi').length
  return Math.max(0, Math.min(sinir.tek_seferde, sinir.kalan) - bekleyen)
}

// ------------------------------------------------------------------ seçme, sürükleme, yapıştırma

$('#sec-dugmesi').addEventListener('click', () => $('#dosya').click())
$('#dosya').addEventListener('change', () => { ekle([...$('#dosya').files], 'secim'); $('#dosya').value = '' })

// Bilgisayarda görsel sayfanın herhangi bir yerine bırakılabilir; alan bırakılacağını gösterir.
addEventListener('dragover', (olay) => {
  olay.preventDefault()
  if (!yukleniyor && sinir.acik) $('#birakma-alani').classList.add('surukleniyor')
})
addEventListener('dragleave', (olay) => { if (!olay.relatedTarget) $('#birakma-alani').classList.remove('surukleniyor') })
addEventListener('drop', (olay) => {
  olay.preventDefault() // tarayıcı bırakılan görseli kendisi açmasın
  $('#birakma-alani').classList.remove('surukleniyor')
  if (olay.dataTransfer?.files.length) ekle([...olay.dataTransfer.files], 'surukle')
})
addEventListener('paste', (olay) => {
  const dosyalar = [...(olay.clipboardData?.files || [])]
  if (dosyalar.length) { olay.preventDefault(); ekle(dosyalar, 'yapistir') }
})

async function ekle(dosyalar, nereden) {
  if (yukleniyor || !sinir.acik || $('#katki').hidden) return
  if (!$('#bitti').hidden) sifirla() // önceki gönderim bittiyse yeni seçim temiz başlar
  const uygun = dosyalar.filter((d) => TURLER.includes(d.type))
  const yer = bosYer()
  const alinan = uygun.slice(0, yer)
  const notlar = []
  if (uygun.length > alinan.length) {
    notlar.push(yer === 0 ? 'Daha fazla görsel seçemezsin.'
      : sinir.kalan < sinir.tek_seferde ? `Bugün en fazla ${sinir.kalan} görsel daha yükleyebilirsin; ilk ${alinan.length} tanesini aldık.`
      : `Tek seferde en fazla ${sinir.tek_seferde} görsel seçebilirsin; ilk ${alinan.length} tanesini aldık.`)
  }
  if (dosyalar.length > uygun.length) notlar.push(`${dosyalar.length - uygun.length} dosya JPEG, PNG ya da WebP olmadığı için alınmadı.`)
  $('#secim-bilgisi').textContent = notlar.join(' ')
  kaydet('katki_secildi', { nereden, adet: dosyalar.length, alinan: alinan.length })
  const yeniler = alinan.map((dosya) => {
    const k = { no: siradaki++, ad: dosya.name, dosya, durum: 'hazirlaniyor' }
    secilenler.push(k)
    listeyeEkle(k)
    return k
  })
  guncelle()
  for (const k of yeniler) await hazirla(k) // sırayla: telefonun belleği dolmasın
  guncelle()
}

// ------------------------------------------------------------------ küçültme

async function hazirla(k) {
  try {
    Object.assign(k, await kucult(k.dosya), { durum: 'hazir' })
  } catch (hata) {
    Object.assign(k, { durum: 'acilamadi', mesaj: hata.message })
    kaydet('katki_hazirlanamadi', { neden: hata.message })
  }
  k.dosya = null // asıl dosyayı bellekte tutma; gönderilecek olan küçültülmüş hâli
  ogeyiGuncelle(k)
  guncelle()
}

async function kucult(dosya) {
  const adres = URL.createObjectURL(dosya)
  try {
    const resim = new Image()
    resim.src = adres
    try { await resim.decode() } catch { throw new Error('Açılamadı') }
    const genislik = resim.naturalWidth
    const yukseklik = resim.naturalHeight
    if (genislik * yukseklik < EN_KUCUK_PIKSEL || Math.min(genislik, yukseklik) < 100) throw new Error('Çok küçük')
    const yuklenecek = await ciz(resim, genislik, yukseklik, EN_UZUN_KENAR, 0.9)
    const onizleme = URL.createObjectURL(await ciz(resim, genislik, yukseklik, ONIZLEME_KENARI, 0.8))
    return { yuklenecek, onizleme }
  } finally {
    URL.revokeObjectURL(adres)
  }
}

// Görseli, en uzun kenarı en fazla `kenar` olacak şekilde beyaz zemine çizip JPEG yapar. Tarayıcı fotoğrafın
// yönünü çizerken uygular; çıkan dosyada konum gibi bilgiler bulunmaz.
function ciz(resim, genislik, yukseklik, kenar, kalite) {
  const oran = Math.min(1, kenar / Math.max(genislik, yukseklik))
  const tuval = document.createElement('canvas')
  tuval.width = Math.max(1, Math.round(genislik * oran))
  tuval.height = Math.max(1, Math.round(yukseklik * oran))
  const baglam = tuval.getContext('2d')
  baglam.fillStyle = '#fff'
  baglam.fillRect(0, 0, tuval.width, tuval.height)
  baglam.drawImage(resim, 0, 0, tuval.width, tuval.height)
  return new Promise((coz, reddet) => tuval.toBlob((blob) => {
    tuval.width = 0 // tuvalin belleği hemen bırakılsın (Safari)
    tuval.height = 0
    if (blob) coz(blob)
    else reddet(new Error('Hazırlanamadı'))
  }, 'image/jpeg', kalite))
}

// ------------------------------------------------------------------ liste

function listeyeEkle(k) {
  const oge = document.createElement('li')
  oge.className = 'secilen'
  const resim = document.createElement('img')
  resim.alt = `Seçilen görsel ${k.no}`
  resim.hidden = true
  const ad = document.createElement('span')
  ad.className = 'secilen-adi'
  ad.textContent = k.ad
  const durum = document.createElement('span')
  durum.className = 'secilen-durumu'
  const kaldir = document.createElement('button')
  kaldir.type = 'button'
  kaldir.className = 'kaldir'
  kaldir.dataset.izle = 'gorsel-kaldir'
  kaldir.setAttribute('aria-label', `${k.no}. görseli kaldır`)
  kaldir.textContent = '×'
  kaldir.addEventListener('click', () => cikar(k))
  oge.append(resim, ad, durum, kaldir)
  k.oge = oge
  $('#secilenler').append(oge)
  ogeyiGuncelle(k)
}

function ogeyiGuncelle(k) {
  const resim = k.oge.querySelector('img')
  if (k.onizleme && !resim.src) { resim.src = k.onizleme; resim.hidden = false; k.oge.querySelector('.secilen-adi').hidden = true }
  k.oge.dataset.durum = k.durum
  k.oge.querySelector('.secilen-durumu').textContent = k.durum === 'acilamadi' ? k.mesaj : DURUM_YAZILARI[k.durum]
  k.oge.title = k.mesaj && k.durum !== 'yuklendi' ? k.mesaj : ''
  k.oge.querySelector('.kaldir').hidden = yukleniyor || k.durum === 'yuklendi'
}

function cikar(k) {
  if (yukleniyor) return
  const i = secilenler.indexOf(k)
  if (i < 0) return
  secilenler.splice(i, 1)
  if (k.onizleme) URL.revokeObjectURL(k.onizleme)
  // Klavyeyle kaldıran kişinin odağı kaybolmasın: sıradaki görselin kaldır düğmesine ya da seç düğmesine geçer
  const sonraki = secilenler.slice(i).concat(secilenler.slice(0, i).reverse()).find((s) => !s.oge.querySelector('.kaldir').hidden)
  k.oge.remove()
  kaydet('katki_kaldirildi', { kalan_secim: secilenler.length })
  guncelle()
  ;(sonraki ? sonraki.oge.querySelector('.kaldir') : $('#sec-dugmesi')).focus()
}

function sifirla() {
  for (const k of secilenler) if (k.onizleme) URL.revokeObjectURL(k.onizleme)
  secilenler.length = 0
  $('#secilenler').replaceChildren()
  $('#bitti').hidden = true
  $('#secim-bilgisi').textContent = ''
  guncelle()
}

// Seçim özeti, gönder düğmesi ve alanların görünürlüğü
function guncelle() {
  const gonderilecek = secilenler.filter((k) => k.durum === 'hazir' || k.durum === 'hata').length
  const hazirlaniyor = secilenler.filter((k) => k.durum === 'hazirlaniyor').length
  const acilamadi = secilenler.filter((k) => k.durum === 'acilamadi').length
  const bitti = !$('#bitti').hidden
  $('#secim-alani').hidden = !sinir.acik && !secilenler.length
  $('#birakma-alani').classList.toggle('kucuk', secilenler.length > 0)
  $('#sec-dugmesi').textContent = secilenler.length ? 'Başka görsel ekle' : 'Görselleri seç'
  $('#sec-dugmesi').disabled = yukleniyor || !sinir.acik || sinir.kalan <= 0
  $('#gonderim').hidden = yukleniyor || !(gonderilecek || hazirlaniyor)
  const ozet = [`${secilenler.length} görsel seçildi`]
  if (hazirlaniyor) ozet.push(`${hazirlaniyor} tanesi hazırlanıyor`)
  if (acilamadi) ozet.push(`${acilamadi} tanesi açılamadı ve gönderilmeyecek`)
  $('#secim-ozeti').textContent = ozet.join(', ')
  const dugme = $('#gonder')
  dugme.disabled = yukleniyor || hazirlaniyor > 0 || !gonderilecek
  dugme.textContent = hazirlaniyor ? 'Görseller hazırlanıyor…'
    : bitti && gonderilecek ? `${gonderilecek} görseli yeniden gönder` : `${gonderilecek} görseli gönder`
}

$('#onay').addEventListener('change', () => {
  if ($('#onay').checked) $('#onay-hatasi').textContent = ''
  kaydet('katki_onay', { isaretli: $('#onay').checked ? 1 : 0 })
})

// ------------------------------------------------------------------ gönderme

$('#gonder').addEventListener('click', gonderHepsini)
$('#baska-ekle').addEventListener('click', () => { sifirla(); kaydet('katki_yeni_secim'); $('#dosya').click() })

async function gonderHepsini() {
  if (!$('#onay').checked) {
    $('#onay-hatasi').textContent = 'Göndermek için önce onay kutusunu işaretle.'
    $('#onay').focus()
    return
  }
  const sira = secilenler.filter((k) => k.durum === 'hazir' || k.durum === 'hata')
  if (!sira.length || yukleniyor) return
  yukleniyor = true
  const bas = performance.now()
  $('#katki-hatasi').textContent = ''
  $('#bitti').hidden = true
  $('#yukleme').hidden = false
  $('#ilerleme').max = sira.length
  addEventListener('beforeunload', ayrilmaUyarisi)
  kaydet('katki_gonderim_basladi', { adet: sira.length })
  secilenler.forEach(ogeyiGuncelle)
  guncelle()
  let biten = 0
  let durduran = null
  ilerlemeyiYaz(0, sira.length)
  for (const k of sira) {
    if (durduran) break
    k.durum = 'yukleniyor'
    k.mesaj = null
    ogeyiGuncelle(k)
    try {
      const veri = await istek('/api/katki', k.yuklenecek)
      k.durum = 'yuklendi'
      k.yuklenecek = null // gönderildi; bellekte tutma
      if (veri.kalan) sinir = veri.kalan
    } catch (hata) {
      // Sınır doldu, yükleme kapandı ya da kimlik yok: bu görselin suçu değil, kalanlar da gönderilmez.
      if (hata.durum === 429 || hata.durum === 401) {
        durduran = hata.message
        k.durum = 'hazir'
        if (hata.veri?.kalan) sinir = hata.veri.kalan
      } else {
        k.durum = 'hata'
        k.mesaj = hata.message
      }
    }
    ogeyiGuncelle(k)
    if (k.durum !== 'hazir') biten++
    ilerlemeyiYaz(biten, sira.length)
  }
  yukleniyor = false
  removeEventListener('beforeunload', ayrilmaUyarisi)
  const yuklenen = sira.filter((k) => k.durum === 'yuklendi').length
  const hatali = sira.filter((k) => k.durum === 'hata').length
  kaydet('katki_gonderim_bitti', { adet: sira.length, yuklenen, hatali, durdu: durduran ? 1 : 0, sure_ms: Math.round(performance.now() - bas) })
  bitir(yuklenen, hatali, sira.length - yuklenen - hatali, durduran)
}

function ayrilmaUyarisi(olay) {
  olay.preventDefault()
  olay.returnValue = ''
}

function ilerlemeyiYaz(biten, toplam) {
  $('#yukleme-yazisi').textContent = `${biten}/${toplam} görsel gönderildi`
  $('#ilerleme').value = biten
}

function bitir(yuklenen, hatali, gonderilmeyen, durduran) {
  $('#yukleme').hidden = true
  $('#bitti-basligi').textContent = yuklenen ? `Teşekkürler! ${yuklenen} meme aldık.` : 'Görseller gönderilemedi.'
  const notlar = []
  if (yuklenen) notlar.push('Ekip inceleyip uygun olanları bir sonraki sürüme ekleyecek.')
  if (hatali) notlar.push(`${hatali} görsel yüklenemedi; aşağıdaki düğmeyle yeniden gönderebilirsin.`)
  if (durduran) notlar.push(durduran, gonderilmeyen ? `${gonderilmeyen} görsel gönderilmedi.` : '')
  $('#bitti-ayrinti').textContent = notlar.filter(Boolean).join(' ')
  $('#bitti').hidden = false
  secilenler.forEach(ogeyiGuncelle)
  sinirlariYaz()
  $('#bitti').focus()
}

basla()
