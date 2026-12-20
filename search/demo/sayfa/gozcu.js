// Gözcü: sayfa açılır açılmaz çalışır ve ziyaretçinin tarayıcısında olanları kayda yollar: JavaScript hataları,
// yüklenemeyen dosyalar, güvenlik kuralı ihlalleri, konsol hata ve uyarıları, yükleme süreleri ve 15 saniyede
// açılmayan sayfa. "Giremiyorum" diyenin ne yaşadığı kişiden log istemeden kayıttan anlaşılsın diye.
// Öteki dosyalar yüklenemese bile çalışsın diye kendi başınadır ve eski tarayıcıların da anlayacağı yazımla yazılmıştır.
// Tarayıcının kendi konsol satırları sayfaya açık değildir; buradakiler sayfanın görebildiği her şeydir.
(function () {
  'use strict'
  var oturum = Math.random().toString(36).slice(2, 10) // aynı açılışın kayıtları raporda birlikte görünsün
  var bas = Date.now()
  var bekleyen = []
  var gonderilen = 0
  var SINIR = 60 // bir açılışta en fazla bu kadar gözcü kaydı
  var zamanlayici = null
  window.gozcuOturumu = oturum

  function kisalt(metin, uzunluk) {
    metin = String(metin == null ? '' : metin)
    return metin.length > uzunluk ? metin.slice(0, uzunluk) + '…' : metin
  }

  function kaydet(tur, ayrinti) {
    if (gonderilen + bekleyen.length >= SINIR) return
    var olay = { tur: tur, zaman: new Date().toISOString(), oturum: oturum, sn: Math.round((Date.now() - bas) / 100) / 10, adres: location.pathname }
    for (var ad in ayrinti) if (Object.prototype.hasOwnProperty.call(ayrinti, ad)) olay[ad] = ayrinti[ad]
    bekleyen.push(olay)
    if (!zamanlayici) zamanlayici = setTimeout(gonder, 1500)
  }

  function gonder(cikista) {
    zamanlayici = null
    if (!bekleyen.length) return
    var parti = bekleyen.splice(0, 20)
    gonderilen += parti.length
    var govde = JSON.stringify(parti)
    try {
      if (cikista === true && navigator.sendBeacon) {
        navigator.sendBeacon('/api/olay', new Blob([govde], { type: 'application/json' }))
      } else {
        var istek = new XMLHttpRequest()
        istek.open('POST', '/api/olay', true)
        istek.setRequestHeader('Content-Type', 'application/json')
        istek.send(govde)
      }
    } catch (e) { /* kayıt gönderilemezse sayfa yine çalışsın */ }
    if (bekleyen.length) zamanlayici = setTimeout(gonder, 1500)
  }

  // JavaScript hataları; eski bir tarayıcı sayfanın bir dosyasını anlayamazsa sözdizimi hatası da burada görünür.
  // Yakalama aşamasında dinlenir: yüklenemeyen betik, stil ve görsel de buraya düşer.
  window.addEventListener('error', function (olay) {
    var hedef = olay.target
    if (hedef && hedef !== window && (hedef.src || hedef.href)) {
      kaydet('kaynak_hatasi', { etiket: hedef.tagName, dosya: kisalt(hedef.src || hedef.href, 160) })
      return
    }
    kaydet('js_hatasi', { mesaj: kisalt(olay.message, 300), dosya: kisalt(olay.filename, 160), satir: olay.lineno, sutun: olay.colno })
  }, true)
  window.addEventListener('unhandledrejection', function (olay) {
    var neden = olay.reason
    kaydet('js_hatasi', { mesaj: kisalt(neden && (neden.stack || neden.message) || neden, 300), soz: 1 })
  })
  document.addEventListener('securitypolicyviolation', function (olay) {
    kaydet('csp_ihlali', { yonerge: olay.violatedDirective, engellenen: kisalt(olay.blockedURI, 160) })
  })
  ;['error', 'warn'].forEach(function (seviye) {
    var asil = window.console && console[seviye]
    if (typeof asil !== 'function') return
    console[seviye] = function () {
      try { kaydet('konsol', { seviye: seviye, mesaj: kisalt(Array.prototype.map.call(arguments, String).join(' '), 300) }) } catch (e) { /* yut */ }
      return asil.apply(console, arguments)
    }
  })

  // Açılış: tarayıcı ve bağlantı bilgisi, sonra yükleme süreleri (milisaniye)
  kaydet('gozcu_basladi', {
    ua: kisalt(navigator.userAgent, 200), dil: navigator.language, ekran: screen.width + 'x' + screen.height,
    pencere: window.innerWidth + 'x' + window.innerHeight, baglanti: navigator.connection ? navigator.connection.effectiveType : null,
    cevrimici: navigator.onLine ? 1 : 0, cerez: navigator.cookieEnabled ? 1 : 0,
  })
  window.addEventListener('load', function () {
    setTimeout(function () {
      var n = window.performance && performance.getEntriesByType && performance.getEntriesByType('navigation')[0]
      if (n) {
        kaydet('yukleme_suresi', {
          dns: Math.round(n.domainLookupEnd - n.domainLookupStart), baglanti: Math.round(n.connectEnd - n.connectStart),
          ilk_bayt: Math.round(n.responseStart), dom: Math.round(n.domContentLoadedEventEnd), yuklendi: Math.round(n.loadEventEnd),
        })
      }
    }, 0)
  })
  // 15 saniyede açılmadıysa sayfanın o anki hâli: hazır mı, ne yazıyor, ortak dosya çalıştı mı
  setTimeout(function () {
    if (document.querySelector('#arama:not([hidden]), #katki:not([hidden])')) return
    var durum = document.getElementById('acilis-durumu')
    var hata = document.getElementById('acilis-hatasi')
    kaydet('takildi', {
      hazir: document.readyState, durum_yazisi: durum && !durum.hidden ? kisalt(durum.textContent, 120) : null,
      hata_yazisi: hata ? kisalt(hata.textContent, 200) : null, ortak_calisti: typeof window.kimlikAl === 'function' ? 1 : 0,
    })
  }, 15000)
  window.addEventListener('pagehide', function () { gonder(true) })
})()
