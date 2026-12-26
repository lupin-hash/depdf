@echo off
setlocal
title DePDF - Windows
set "DEPDF_SELF=%~f0"
set "DEPDF_MODE="
if /I "%~1"=="--choose-folder" set "DEPDF_MODE=choose"
if /I "%~1"=="--local" set "DEPDF_MODE=local"
if /I "%~1"=="--fallback" set "DEPDF_MODE=fallback"
if /I "%~1"=="--check" set "DEPDF_MODE=check"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -STA -NoProfile -ExecutionPolicy Bypass -Command "$s=[IO.File]::ReadAllText($env:DEPDF_SELF); $s=$s.Split([string[]]@('#'+'BUNDLE'),2,[StringSplitOptions]::None)[0]; Invoke-Expression $s.Substring($s.IndexOf('#'+'PSBEGIN',[StringComparison]::Ordinal)+8)"
if errorlevel 1 (
  if /I not "%~1"=="--check" pause
  exit /b 1
)
exit /b
#PSBEGIN
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$embeddedHash = ''
Add-Type -AssemblyName System.IO.Compression.FileSystem

function Get-ArchiveHash($file) {
    $sha = [Security.Cryptography.SHA256]::Create()
    $stream = [IO.File]::OpenRead($file)
    try { return [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-','') }
    finally { $stream.Dispose(); $sha.Dispose() }
}

function Get-VerifiedArchive($url, $hash, $cache) {
    if ($hash -notmatch '^[a-f0-9]{64}$') { throw 'Invalid download digest.' }
    $zip = Join-Path $cache "$hash.zip"
    if ((Test-Path -LiteralPath $zip) -and (Get-ArchiveHash $zip) -eq $hash) { return $zip }
    Write-Host ('Downloading ' + ($url.Split('/')[-1]) + ' ...') -ForegroundColor Cyan
    $temp = Join-Path $cache ([guid]::NewGuid().ToString('N') + '.part')
    try {
        Invoke-WebRequest -Uri $url -OutFile $temp -UseBasicParsing -TimeoutSec 180
        if ((Get-ArchiveHash $temp) -ne $hash) { throw 'Download checksum mismatch.' }
        Move-Item -LiteralPath $temp -Destination $zip -Force
    } finally {
        if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp -Force }
    }
    return $zip
}

# Verify the extracted tree, including the DLLs, before executing cached code.
function Get-TreeHash($dir) {
    $names = [string[]]@(Get-ChildItem -LiteralPath $dir -File -Recurse -Force | ForEach-Object {
        $_.FullName.Substring($dir.Length + 1).Replace('\','/')
    })
    [Array]::Sort($names, [StringComparer]::Ordinal)
    $entries = foreach ($name in $names) {
        $file = Join-Path $dir $name
        $name + ':' + (Get-ArchiveHash $file)
    }
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        return [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes(($entries -join '|')))).Replace('-','')
    } finally { $sha.Dispose() }
}

function Expand-VerifiedTree($root, $name, $archives) {
    $target = Join-Path $root $name
    $receipt = "$target.sha256"
    if ((Test-Path -LiteralPath $receipt) -and (Test-Path -LiteralPath $target)) {
        if ((Get-TreeHash $target) -eq [IO.File]::ReadAllText($receipt)) { return $target }
    }
    $stage = Join-Path $root ('.stage-' + [guid]::NewGuid().ToString('N'))
    [IO.Directory]::CreateDirectory($stage) | Out-Null
    try {
        foreach ($archive in $archives) {
            [IO.Compression.ZipFile]::ExtractToDirectory($archive, $stage)
        }
        $digest = Get-TreeHash $stage
        if (Test-Path -LiteralPath $target) {
            [IO.Directory]::Move($target, ($target + '.damaged-' + [guid]::NewGuid().ToString('N')))
        }
        [IO.Directory]::Move($stage, $target)
        [IO.File]::WriteAllText($receipt, $digest)
    } finally {
        if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
    }
    return $target
}

function Install-PrivateRuntime($root) {
    $arch = $env:PROCESSOR_ARCHITEW6432
    if (-not $arch) { $arch = $env:PROCESSOR_ARCHITECTURE }
    switch ($arch) {
        'AMD64' {
            $tag = 'amd64'; $vc = 'x64'
            $pythonHash = '4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3'
            $wheel = '4a/61/d563bbccba262f9dd6d2d35ccb72593648184d886188efb12d9ce8f34dd6/pymupdf-1.28.2-cp310-abi3-win_amd64.whl'
            $wheelHash = 'ebd244918798502d7b4504c90410d1711a4d7675a32584ca30f1bab419ecbffe'
        }
        'ARM64' {
            $tag = 'arm64'; $vc = 'arm64'
            $pythonHash = '3065efc3d382d1cda66757ac71ade11904fa6e350f5a97eb74811acd71ba5532'
            $wheel = 'e2/93/08f404a1f0155fe24137cf2d3aabd3e2b4b08c62053ed89c60f2611be3e9/pymupdf-1.28.2-cp310-abi3-win_arm64.whl'
            $wheelHash = 'ffe91a24edc75c80da2a4b62f50fc0f54632d34fc8fe4cbc48e5c7ff07cf8fb4'
        }
        'x86' {
            $tag = 'win32'; $vc = 'x86'
            $pythonHash = '084b9eb24cb848605c895d05b738fbc2572efc8b4c18c415a824065864a2b853'
            $wheel = '52/60/1fb6e64676f7500ebe89054b9e5bbbe14d3101c92d5f1a40ac9a35227673/pymupdf-1.28.2-cp310-abi3-win32.whl'
            $wheelHash = '530ef543a3885b3b81cb72a854e7c5a625a9233201221132bb6c31698c6a2bdb'
        }
        default { throw 'Unsupported processor architecture.' }
    }
    $python = Get-VerifiedArchive "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-$tag.zip" $pythonHash $root
    $package = Get-VerifiedArchive "https://files.pythonhosted.org/packages/$wheel" $wheelHash $root
    $dir = Expand-VerifiedTree $root "python-3.12.10-pymupdf-1.28.2-$tag" @($python, $package)
    $exe = Join-Path $dir 'python.exe'
    $probe = "import pymupdf as p; assert p.VersionBind == '1.28.2'; d=p.open(); d.new_page(); assert d.tobytes()"
    & $exe -I -B -c $probe
    if ($LASTEXITCODE -ne 0) {
        & $exe -I -B -c "import ctypes; ctypes.WinDLL('msvcp140.dll')"
        if ($LASTEXITCODE -ne 0) {
            Write-Host 'Installing Microsoft Visual C++ Runtime. Windows may ask for approval.' -ForegroundColor Cyan
            $setup = Join-Path $root ('vc-' + [guid]::NewGuid().ToString('N') + '.exe')
            try {
                Invoke-WebRequest -Uri "https://aka.ms/vs/17/release/vc_redist.$vc.exe" -OutFile $setup -UseBasicParsing -TimeoutSec 180
                $sig = Get-AuthenticodeSignature -LiteralPath $setup
                if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch '^CN=Microsoft Corporation,') {
                    throw 'Microsoft installer signature verification failed.'
                }
                $installer = Start-Process -FilePath $setup -ArgumentList '/install /passive /norestart' -Wait -PassThru
                if ($installer.ExitCode -notin 0,3010,1638) { throw 'Microsoft runtime setup failed.' }
            } finally {
                if (Test-Path -LiteralPath $setup) { Remove-Item -LiteralPath $setup -Force }
            }
        }
        & $exe -I -B -c $probe
        if ($LASTEXITCODE -ne 0) { throw 'The native PDF engine failed its startup check.' }
    }
    return $exe
}
function Test-PortFree([int]$p) {
    $t = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, $p)
    try { $t.Start(); $t.Stop(); return $true } catch { return $false }
}

# Open as an app window (no tabs or address bar) using Edge or Chrome if installed.
function Open-App([string]$url) {
    $appExe = $null
    foreach ($rel in @('Microsoft\Edge\Application\msedge.exe', 'Google\Chrome\Application\chrome.exe')) {
        foreach ($base in @($env:ProgramFiles, ${env:ProgramFiles(x86)}, $env:LOCALAPPDATA)) {
            if ($base) {
                $c = Join-Path $base $rel
                if (Test-Path -LiteralPath $c) { $appExe = $c; break }
            }
        }
        if ($appExe) { break }
    }
    if ($appExe) { Start-Process -FilePath $appExe -ArgumentList "--app=$url" } else { Start-Process $url }
}

function Test-AppFiles($base) {
    foreach ($name in 'windows\host.py','www\index.html','www\app.js','www\worker.js','www\windows-backend.js','www\engine\pdf_engine.py','www\vendor\pymupdf.whl','www\vendor\pyodide\pyodide.asm.wasm') {
        if (-not (Test-Path -LiteralPath (Join-Path $base $name) -PathType Leaf)) { return $false }
    }
    return $true
}

# A checkout may use either LF or CRLF. Never execute an arbitrary sibling Python file.
function Test-Checkout($base) {
    if (-not (Test-AppFiles $base)) { return $false }
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $digests = foreach ($name in 'windows/host.py','www/engine/pdf_engine.py','www/index.html','www/app.js','www/windows-backend.js','www/worker.js') {
            $text = [IO.File]::ReadAllText((Join-Path $base $name)).Replace("`r`n","`n")
            [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($text))).Replace('-','')
        }
        $actual = [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::ASCII.GetBytes(($digests -join '')))).Replace('-','')
        return $actual -eq 'FA0BA0A60A5FDA8AD9110A122AC76FA06ABF7BA8D679B076E518A78DCAB49AD0'
    } finally { $sha.Dispose() }
}

function Get-EmbeddedBundle($root) {
    $zip = Join-Path $root "$embeddedHash.zip"
    if (-not (Test-Path -LiteralPath $zip) -or (Get-ArchiveHash $zip) -ne $embeddedHash) {
        $source = [IO.File]::ReadAllText($env:DEPDF_SELF)
        $encoded = $source.Substring($source.IndexOf('#'+'BUNDLE',[StringComparison]::Ordinal) + 7)
        [IO.File]::WriteAllBytes($zip, [Convert]::FromBase64String($encoded.Trim()))
        if ((Get-ArchiveHash $zip) -ne $embeddedHash) { throw 'Bundled application checksum mismatch.' }
    }
    return Expand-VerifiedTree $root "app-$embeddedHash" @($zip)
}

function Get-CachedBundle($root) {
    foreach ($name in 'current.txt', 'current.txt.bak') {
        $pointer = Join-Path $root $name
        if (-not (Test-Path -LiteralPath $pointer)) { continue }
        $hash = [IO.File]::ReadAllText($pointer).Trim()
        if ($hash -notmatch '^[a-f0-9]{64}$') { continue }
        $zip = Join-Path $root "$hash.zip"
        if ((Test-Path -LiteralPath $zip) -and (Get-ArchiveHash $zip) -eq $hash) {
            return Expand-VerifiedTree $root "app-$hash" @($zip)
        }
    }
    if ($embeddedHash) { return Get-EmbeddedBundle $root }
    return $null
}

function Get-WindowsBundle($root) {
    # Only the release workflow publishes this pair. Keep the old bundle until the
    # new download, its checksum, and the matching native host have passed checks.
    $release = 'https://github.com/lupin-hash/depdf/releases/download/windows-v1.0'
    $pointer = Join-Path $root 'current.txt'
    $previous = ''
    if (Test-Path -LiteralPath $pointer) {
        $previous = [IO.File]::ReadAllText($pointer).Trim()
    }
    if ($embeddedHash -and -not $previous) { return Get-EmbeddedBundle $root }
    try {
        $info = Invoke-RestMethod -Uri "$release/DePDF-Windows.json" -UseBasicParsing -TimeoutSec 8 -Headers @{'Cache-Control'='no-cache'}
        if ($info -is [string]) { $info = ConvertFrom-Json -InputObject $info }
        if ($info.api -ne 1 -or $info.pymupdf -ne '1.28.2' -or $info.sha256 -notmatch '^[a-f0-9]{64}$') {
            throw 'This release requires a newer BAT.'
        }
        $hash = [string]$info.sha256
        $zip = Get-VerifiedArchive "$release/DePDF-Windows.zip" $hash $root
        $path = Expand-VerifiedTree $root "app-$hash" @($zip)
        if (-not (Test-AppFiles $path)) { throw 'Incomplete Windows bundle.' }
        return $path
    } catch {
        Write-Host ('Update unavailable: ' + $_.Exception.Message) -ForegroundColor Yellow
    }
    return Get-CachedBundle $root
}

function Save-BundleVersion($root, $path) {
    $name = Split-Path -Leaf $path
    if ($name -notmatch '^app-([a-f0-9]{64})$') { return }
    $hash = $Matches[1]
    $pointer = Join-Path $root 'current.txt'
    if ((Test-Path -LiteralPath $pointer) -and [IO.File]::ReadAllText($pointer) -eq $hash) { return }
    $next = Join-Path $root ([guid]::NewGuid().ToString('N') + '.tmp')
    [IO.File]::WriteAllText($next, $hash)
    if (Test-Path -LiteralPath $pointer) { [IO.File]::Replace($next, $pointer, "$pointer.bak") }
    else { [IO.File]::Move($next, $pointer) }
}

# Give a checkout installation the same offline bundle as the portable BAT.
function Save-CheckoutBundle($cache, $app) {
    Add-Type -AssemblyName System.IO.Compression
    $temp = Join-Path $cache ([guid]::NewGuid().ToString('N') + '.zip')
    try {
        $archive = [IO.Compression.ZipFile]::Open($temp, 'Create')
        try {
            $files = @(Get-Item -LiteralPath (Join-Path $app 'windows\host.py'))
            $files += Get-ChildItem -LiteralPath (Join-Path $app 'www') -File -Recurse |
                Where-Object { $_.Extension -in '.py','.css','.js','.html','.webmanifest','.png','.whl','.json','.wasm','.zip' }
            foreach ($file in $files) {
                $name = $file.FullName.Substring($app.Length + 1).Replace('\','/')
                [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($archive, $file.FullName, $name) | Out-Null
            }
        } finally { $archive.Dispose() }
        $hash = Get-ArchiveHash $temp
        $zip = Join-Path $cache "$hash.zip"
        if (-not [IO.File]::Exists($zip)) { [IO.File]::Move($temp, $zip) }
        Save-BundleVersion $cache (Join-Path $cache "app-$hash")
    } finally {
        if ([IO.File]::Exists($temp)) { [IO.File]::Delete($temp) }
    }
}

function Install-DesktopShortcut($cache, $app, $standalone, $desktop) {
    if ($env:DEPDF_MODE -in 'local','check','fallback') { return }
    try {
        $launcher = Join-Path $cache 'DePDF-Windows.bat'
        if ($env:DEPDF_SELF -ne $launcher) {
            $changed = -not [IO.File]::Exists($launcher) -or (Get-ArchiveHash $launcher) -ne (Get-ArchiveHash $env:DEPDF_SELF)
            if (-not $standalone -and ($changed -or -not [IO.File]::Exists((Join-Path $cache 'current.txt')))) {
                Save-CheckoutBundle $cache $app
            }
            if ($changed) {
                $temp = Join-Path $cache ([guid]::NewGuid().ToString('N') + '.tmp')
                [IO.File]::Copy($env:DEPDF_SELF, $temp)
                if ([IO.File]::Exists($launcher)) { [IO.File]::Replace($temp, $launcher, "$launcher.bak") }
                else { [IO.File]::Move($temp, $launcher) }
            }
        }
        $shell = New-Object -ComObject WScript.Shell
        $description = 'Open DePDF - local PDF processing'
        foreach ($name in 'DePDF.lnk','DePDF (Windows).lnk') {
            $path = Join-Path $desktop $name
            $link = $shell.CreateShortcut($path)
            if (-not [IO.File]::Exists($path) -or $link.Description -eq $description) { break }
            $link = $null
        }
        if (-not $link) { throw 'Both shortcut names are already in use.' }
        $link.TargetPath = $launcher
        $link.WorkingDirectory = $cache
        $link.Description = $description
        $link.Arguments = ''
        $icon = Join-Path $cache 'DePDF.ico'
        $png = Join-Path $app 'www\icons\icon-192.png'
        if ([IO.File]::Exists($png)) {
            # ICO directory with one 192x192 PNG entry at byte 22.
            $bytes = [IO.File]::ReadAllBytes($png)
            [byte[]]$header = 0,0,1,0,1,0,192,192,0,0,1,0,32,0
            if (-not [IO.File]::Exists($icon)) {
                [IO.File]::WriteAllBytes($icon, ($header + [BitConverter]::GetBytes($bytes.Length) + @(22,0,0,0) + $bytes))
            }
            $link.IconLocation = "$icon,0"
        }
        $link.Save()
        Write-Host "Desktop shortcut: $path" -ForegroundColor Green
    } catch {
        Write-Host ("Could not create the desktop shortcut: " + $_.Exception.Message) -ForegroundColor Yellow
    }
}

function Initialize-InstallRoot([string]$folder) {
    if ($folder -notmatch '^[A-Za-z]:[\\/]') { throw 'Choose a folder on a local drive.' }
    $full = [IO.Path]::GetFullPath($folder)
    $target = Join-Path $full 'windows-v1'
    [IO.Directory]::CreateDirectory($target) | Out-Null
    $probe = Join-Path $target ([guid]::NewGuid().ToString('N') + '.tmp')
    [IO.File]::Create($probe).Dispose()
    [IO.File]::Delete($probe)
    return $full
}

function Select-InstallFolder([string]$initial) {
    Add-Type -AssemblyName System.Windows.Forms
    [System.Windows.Forms.Application]::EnableVisualStyles()
    $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
    try {
        $dialog.Description = 'Choose or create a folder for DePDF. Files and updates will go in a windows-v1 subfolder.'
        $dialog.ShowNewFolderButton = $true
        if ([IO.Directory]::Exists($initial)) { $dialog.SelectedPath = $initial }
        if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {
            return $dialog.SelectedPath
        }
    } finally { $dialog.Dispose() }
}

function Get-InstallRoot {
    $default = Join-Path $env:LOCALAPPDATA 'DePDF'
    $cfg = Join-Path $env:APPDATA 'DePDF\location.txt'
    if ($env:DEPDF_MODE -ne 'choose' -and (Test-Path -LiteralPath $cfg)) {
        try {
            $saved = [IO.File]::ReadAllText($cfg).Trim()
            return Initialize-InstallRoot $saved
        } catch {
            if ($env:DEPDF_MODE -eq 'check') { throw }
            Write-Host "Saved location unavailable: $($_.Exception.Message)" -ForegroundColor Yellow
        }
    }
    # Diagnostics and CI should never wait for input or select a location for the user.
    if ($env:DEPDF_MODE -eq 'check') { return Initialize-InstallRoot $default }
    $initial = $default
    if ([IO.File]::Exists($cfg)) {
        try { $initial = [IO.File]::ReadAllText($cfg).Trim() } catch { $initial = $default }
    }
    while ($true) {
        $choice = Select-InstallFolder $initial
        if (-not $choice) { return $null }
        try {
            $selected = Initialize-InstallRoot $choice
            break
        } catch {
            [System.Windows.Forms.MessageBox]::Show(
                "Cannot install in this folder. $($_.Exception.Message)",
                'DePDF setup', 'OK', 'Warning') | Out-Null
        }
    }
    [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($cfg)) | Out-Null
    $temp = "$cfg.$([guid]::NewGuid().ToString('N')).tmp"
    [IO.File]::WriteAllText($temp, $selected)
    if ([IO.File]::Exists($cfg)) { [IO.File]::Replace($temp, $cfg, "$cfg.bak") }
    else { [IO.File]::Move($temp, $cfg) }
    return $selected
}

try {
    $base = Split-Path -Parent $env:DEPDF_SELF
    $root = Get-InstallRoot
    if (-not $root) { exit 0 }
    $cache = Join-Path $root 'windows-v1'
    Write-Host "Installation folder: $cache" -ForegroundColor Cyan
    [IO.Directory]::CreateDirectory($cache) | Out-Null
    $standalone = $false
    if ($env:DEPDF_MODE -eq 'local') {
        if (-not (Test-AppFiles $base)) { throw 'Local checkout is incomplete.' }
        $app = $base
    } elseif (Test-Checkout $base) {
        $app = $base
    } else {
        $standalone = $true
        $app = Get-WindowsBundle $cache
    }
    if (-not $app) {
        if ($env:DEPDF_MODE -eq 'check') { throw 'Cannot verify an installed Windows bundle.' }
        if (-not (Test-Path -LiteralPath (Join-Path $root 'www\index.html'))) {
            throw 'No verified Windows bundle is available. Connect to the internet or use the complete checkout.'
        }
        $app = $root
        $env:DEPDF_MODE = 'fallback'
    }
    Write-Host "DePDF files: $app" -ForegroundColor Green
    $www = Join-Path $app 'www'
    $exe = $null
    if ($env:DEPDF_MODE -ne 'fallback') {
        try {
            $exe = Install-PrivateRuntime $cache
            $hostFile = Join-Path $app 'windows\host.py'
            if ($env:DEPDF_MODE -eq 'check' -or $standalone) {
                & $exe -I -B $hostFile --check
                if ($LASTEXITCODE -ne 0) {
                    $previous = Get-CachedBundle $cache
                    if (-not $standalone -or -not $previous -or $previous -eq $app) { throw 'Native host self-test failed.' }
                    Write-Host 'Update failed its startup check. Restoring the previous installation.' -ForegroundColor Yellow
                    $app = $previous
                    $www = Join-Path $app 'www'
                    $hostFile = Join-Path $app 'windows\host.py'
                    & $exe -I -B $hostFile --check
                    if ($LASTEXITCODE -ne 0) { throw 'Previous host failed its startup check.' }
                }
            }
            if ($standalone) { Save-BundleVersion $cache $app }
            if ($env:DEPDF_MODE -eq 'check') { return }
        } catch {
            if ($env:DEPDF_MODE -eq 'check') { throw }
            Write-Host ('Native startup failed: ' + $_.Exception.Message) -ForegroundColor Yellow
            $exe = $null
        }
    }
    $served = $false
    if ($exe) {
        foreach ($port in 48711..48720) {
            if (-not (Test-PortFree $port)) { continue }
            $arguments = @('-I', '-B', ('"' + $hostFile + '"'), '--port', "$port", '--no-browser')
            $proc = Start-Process -FilePath $exe -ArgumentList $arguments -NoNewWindow -PassThru
            $ready = $false
            for ($i = 0; $i -lt 80; $i++) {
                if ($proc.HasExited) { break }
                $tc = New-Object System.Net.Sockets.TcpClient
                try { $tc.Connect('127.0.0.1', $port); $ready = $true; break }
                catch { Start-Sleep -Milliseconds 250 }
                finally { $tc.Close() }
            }
            if ($ready -and -not $proc.HasExited) {
                $url = "http://127.0.0.1:$port/"
                Write-Host "DePDF is running at $url (native preferred)" -ForegroundColor Green
                Write-Host 'Keep this window open while using DePDF. Close it to stop.'
                Install-DesktopShortcut $cache $app $standalone ([Environment]::GetFolderPath("DesktopDirectory"))
                Open-App $url
                $proc.WaitForExit()
                $served = $true
            } elseif (-not $proc.HasExited) { $proc.Kill() }
            break
        }
    }
    if (-not $served) { Write-Host 'Using bundled WebAssembly.' -ForegroundColor Yellow }
    # ---- Fallback: built-in PowerShell server (used when Python 3 is not installed) ----
    if (-not $served) {
        $mime = @{
            '.html' = 'text/html; charset=utf-8';  '.js'  = 'text/javascript; charset=utf-8'
            '.css'  = 'text/css; charset=utf-8';   '.json' = 'application/json'
            '.wasm' = 'application/wasm';          '.webmanifest' = 'application/manifest+json'
            '.png'  = 'image/png';                 '.svg' = 'image/svg+xml'
            '.zip'  = 'application/zip';           '.whl' = 'application/octet-stream'
            '.py'   = 'text/plain; charset=utf-8'
        }
        $wwwFull = [IO.Path]::GetFullPath($www).TrimEnd('\') + '\'

        $listener = $null
        foreach ($p in 48711..48720) {
            $l = New-Object System.Net.HttpListener
            $l.Prefixes.Add("http://127.0.0.1:$p/")
            try { $l.Start(); $listener = $l; $port = $p; break } catch { $l.Close() }
        }
        if (-not $listener) { throw 'Could not find a free port to run DePDF on.' }

        $url = "http://127.0.0.1:$port/"
        Write-Host ''
        Write-Host "DePDF is running at $url (built-in server)" -ForegroundColor Green
        Write-Host ('Stored in: ' + $root)
        Write-Host 'DePDF should open in its own window now. Keep this black window open while you use it.'
        Write-Host 'Close this black window to stop DePDF. Your PDFs never leave this computer.'
        Write-Host 'Files served (if loading ever gets stuck, the last line below shows which file):' -ForegroundColor DarkGray
        Install-DesktopShortcut $cache $app $standalone ([Environment]::GetFolderPath("DesktopDirectory"))
        Open-App $url

        while ($listener.IsListening) {
            $ctx = $listener.GetContext()
            $rel = ''
            try {
                $rel = [Uri]::UnescapeDataString($ctx.Request.Url.AbsolutePath).TrimStart('/')
                if ($rel -eq '') { $rel = 'index.html' }
                Write-Host ("  " + $rel) -NoNewline -ForegroundColor DarkGray
                $full = [IO.Path]::GetFullPath((Join-Path $www ($rel -replace '/', '\')))
                if (-not $full.StartsWith($wwwFull, [StringComparison]::OrdinalIgnoreCase) -or
                    -not (Test-Path -LiteralPath $full -PathType Leaf)) {
                    $ctx.Response.StatusCode = 404
                    Write-Host '  404' -ForegroundColor DarkGray
                } else {
                    $type = $mime[[IO.Path]::GetExtension($full).ToLowerInvariant()]
                    if (-not $type) { $type = 'application/octet-stream' }
                    $bytes = [IO.File]::ReadAllBytes($full)
                    $ctx.Response.ContentType = $type
                    $ctx.Response.ContentLength64 = $bytes.Length
                    $ctx.Response.OutputStream.Write($bytes, 0, $bytes.Length)
                    Write-Host ('  ok ' + $bytes.Length + ' bytes') -ForegroundColor DarkGray
                }
            } catch {
                Write-Host '  failed' -ForegroundColor DarkGray
                try { $ctx.Response.StatusCode = 500 } catch { }
            } finally {
                try { $ctx.Response.Close() } catch { }
            }
        }
    }
} catch {
    Write-Host ''
    Write-Host ('Something went wrong: ' + $_.Exception.Message) -ForegroundColor Red
    exit 1
}
