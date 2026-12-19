# MemeScout arama denemesi: sunucuyu ve Cloudflare tünelini açar.
# Bu pencere açık kaldıkça site açıktır; pencereyi kapatınca ya da Ctrl+C'ye basınca ikisi de kapanır.
# Her açılışta link değişir.
# Çalıştırma: powershell -ExecutionPolicy Bypass -File search\demo\baslat.ps1 (repo kökünden)
# Bilgisayar açılınca kendiliğinden çalışması için Görev Zamanlayıcı'ya eklenebilir.

$ErrorActionPreference = 'Stop'
# Monitörsüz çalışırken neler olduğu SSH'tan okunabilsin: pencerede yazanların hepsi site.log'a da yazılır.
Start-Transcript -Path (Join-Path $PSScriptRoot 'site.log') -Append | Out-Null
# Betik search\demo içinde durur; yollar betiğin yerinden bulunur.
$aramaKoku = Split-Path -Parent $PSScriptRoot
$kok = Split-Path -Parent $aramaKoku
# Ekran kartı ortamı varsa bge-m3 orada çalışır (bir aramanın kodlaması 0,9 yerine 0,1 sn); yoksa işlemci ortamı.
# Sanal ortam search\.venv-gpu, proje klasörünün yanındaki <klasör>-venv ya da search\.venv olabilir.
$py = @((Join-Path $aramaKoku '.venv-gpu\Scripts\python.exe'), "$kok-venv\Scripts\python.exe", (Join-Path $aramaKoku '.venv\Scripts\python.exe')) |
    Where-Object { Test-Path $_ } | Select-Object -First 1
# Proje kökünde hf klasörü varsa bge-m3 oradan açılır; yoksa Hugging Face'in varsayılan önbelleği.
if (Test-Path (Join-Path $kok 'hf')) { $env:HF_HOME = Join-Path $kok 'hf' }
# Oylara göre geçici arama ayarı (5 Kasım): kapatmak için bu satırı silip sunucuyu yeniden başlat.
$env:DEMO_AYAR = '1'
$adres = 'http://127.0.0.1:8765'
# Linki uzaktan okuyup Vercel'e yazabilmek için tünel açılınca buraya da yazılır.
$linkDosyasi = Join-Path $PSScriptRoot 'tunel_linki.txt'

# winget kullanıcıya kurduğunda PATH yalnızca yeni açılan pencerelerde güncellenir; kurulum klasörüne de bakılır.
$cloudflared = (Get-Command cloudflared -ErrorAction SilentlyContinue).Source
if (-not $cloudflared) {
    $cloudflared = Get-ChildItem (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages') -Recurse -Filter cloudflared.exe -ErrorAction SilentlyContinue |
        Select-Object -First 1 -ExpandProperty FullName
}
if (-not $cloudflared -and (Test-Path (Join-Path $kok 'cloudflared.exe'))) { $cloudflared = Join-Path $kok 'cloudflared.exe' }
if (-not $cloudflared) {
    Write-Host 'cloudflared kurulu değil. Kurmak için: winget install --id Cloudflare.cloudflared --scope user' -ForegroundColor Red
    exit 1
}

Write-Host 'Sunucu açılıyor, model yükleniyor (yarım dakika kadar sürebilir)...' -ForegroundColor Cyan
$sunucu = Start-Process -FilePath $py -ArgumentList 'demo\sunucu.py' -WorkingDirectory $aramaKoku -NoNewWindow -PassThru
try {
    $hazir = $false
    for ($i = 0; $i -lt 180 -and -not $hazir; $i++) {
        Start-Sleep -Seconds 1
        if ($sunucu.HasExited) { throw 'Sunucu kapandı; yukarıdaki mesaja bak.' }
        try { $hazir = (Invoke-RestMethod "$adres/api/saglik" -TimeoutSec 2).hazir } catch {}
    }
    if (-not $hazir) { throw 'Sunucu üç dakikada hazır olmadı.' }
    Write-Host "Rapor (yalnızca bu bilgisayardan açılır): $adres/rapor" -ForegroundColor Green
    Write-Host 'Tünel açılıyor...' -ForegroundColor Cyan
    # cloudflared kayıtlarını hata akışına yazar; betik bu satırlarda durmasın.
    $ErrorActionPreference = 'Continue'
    # api.trycloudflare.com cloudflared'in kendi adresidir; sitenin linki rastgele kelimelerden oluşur.
    & $cloudflared tunnel --no-autoupdate --url $adres 2>&1 | ForEach-Object {
        $satir = "$_"
        if ($satir -match 'https://(?!api\.)[a-z0-9-]+\.trycloudflare\.com') {
            Write-Host ''
            Write-Host "  SİTENİN LİNKİ: $($Matches[0])" -ForegroundColor Green
            Set-Content -Path $linkDosyasi -Value $Matches[0] -Encoding ascii
            Write-Host '  Linki yalnızca tanıdıklarınla paylaş. Kapatmak için Ctrl+C.' -ForegroundColor Green
            Write-Host ''
        } elseif ($satir -match '\s(ERR|WRN)\s|failed|error') {
            Write-Host $satir -ForegroundColor Yellow
        }
    }
    Write-Host "Tünel kapandı (çıkış kodu $LASTEXITCODE)." -ForegroundColor Red
} finally {
    if ($sunucu -and -not $sunucu.HasExited) { Stop-Process -Id $sunucu.Id -Force }
}
