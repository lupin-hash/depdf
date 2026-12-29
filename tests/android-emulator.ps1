# Disposable Android 36 AVD. No existing virtual device or physical phone is modified.
param([ValidateRange(5554,5682)][int]$Port=5582,[switch]$CheckOnly,[ValidateRange(1,60)][int]$BootMinutes=20,[switch]$LocalRuntime)
$ErrorActionPreference='Stop'
Set-Location (Split-Path $PSScriptRoot)
if ($LocalRuntime) {
    # Some Windows environments cannot resolve QEMU's DLLs from PATH.
    # Copy the SDK runtime and stage its DLLs beside QEMU without editing the SDK.
    $sdk = $env:ANDROID_HOME
    if (!$sdk) { $sdk = $env:ANDROID_SDK_ROOT }
    if (!$sdk) { $sdk = 'D:\Applications\AndroidStudio' }
    $source = Join-Path $sdk 'emulator'
    $runtime = Join-Path $PWD ('build\runtime-'+[guid]::NewGuid().ToString('N')+'\emulator')
    [void][IO.Directory]::CreateDirectory($runtime)
    & robocopy $source $runtime /E /R:0 /W:0 /NFL /NDL /NJH /NJS /NP
    if ($LASTEXITCODE -ge 8) { throw 'Failed to stage the Android emulator' }
    foreach ($sub in '.', 'lib64', 'lib64\qt\lib', 'lib64\gles_swiftshader', 'lib64\vulkan') {
        Get-ChildItem -LiteralPath (Join-Path $runtime $sub) -Filter '*.dll' -File |
            Copy-Item -Destination (Join-Path $runtime 'qemu\windows-x86_64')
    }
    Write-Output "Local emulator copy in $runtime"
    & .\tools\check-emulator.ps1 -EmulatorDirectory $runtime
} else {
    & .\tools\check-emulator.ps1
    $runtime = Join-Path $env:ANDROID_HOME 'emulator'
}
if ($CheckOnly) { return }
$env:ADB=Join-Path $env:ANDROID_HOME 'platform-tools\adb.exe'
$emulator=Join-Path $runtime 'emulator.exe'
$apk=(Resolve-Path 'dist\DePDF-debug.apk').Path
$serial="emulator-$Port"
if ($Port % 2) { throw 'Use an even emulator console port' }
$base=Join-Path $PWD ('build\avd-'+[guid]::NewGuid().ToString('N').Substring(0,8))
$env:ANDROID_AVD_HOME=$base
$avd=Join-Path $base 'DePDF.avd'
[void][IO.Directory]::CreateDirectory($avd)
@"
avd.ini.encoding=UTF-8
path=$avd
target=android-36
"@ | Set-Content (Join-Path $base 'DePDF.ini') -Encoding ascii
@'
AvdId=DePDF
avd.ini.displayname=DePDF
abi.type=x86_64
hw.cpu.arch=x86_64
hw.cpu.ncore=2
hw.ramSize=2560
hw.lcd.width=720
hw.lcd.height=1280
hw.lcd.density=320
hw.gpu.enabled=yes
hw.keyboard=yes
hw.audioInput=no
hw.camera.back=none
hw.camera.front=none
image.sysdir.1=system-images\android-36\google_apis_playstore\x86_64\
disk.dataPartition.size=3G
tag.id=google_apis_playstore
PlayStore.enabled=true
'@ | Set-Content (Join-Path $avd 'config.ini') -Encoding ascii
$fixture=Join-Path $base 'test.pdf'
& dist\desktop\runtime\python.exe -I -B -c "import sys,pymupdf as f; d=f.open(); d.new_page().insert_text((50,90),'Example'); d.save(sys.argv[1],encryption=f.PDF_ENCRYPT_AES_256,user_pw='test',owner_pw='owner')" $fixture
if($LASTEXITCODE){throw 'Could not prepare encrypted fixture'}
Write-Output "Starting test AVD in $base"
# A shared adb daemon may belong to another Windows account and use a different key.
$probe = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,0)
try {
    $probe.Start()
    $serverPort = $probe.LocalEndpoint.Port
} finally {
    $probe.Stop()
}
$listeners = [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
foreach ($number in $Port,($Port+1),$serverPort) {
    if ($listeners.Port -contains $number) { throw "Test port $number is occupied" }
}
$oldPort = $env:ANDROID_ADB_SERVER_PORT
$oldSocket = $env:ADB_SERVER_SOCKET
$env:ADB_SERVER_SOCKET = $null
$env:ANDROID_ADB_SERVER_PORT = "$serverPort"
$proc = $null
try {
    & $env:ADB start-server
    if ($LASTEXITCODE) { throw "Could not start test adb on $serverPort" }
    $proc=Start-Process -FilePath $emulator -ArgumentList @('-avd','DePDF','-port',$Port,'-no-window','-no-boot-anim','-no-audio','-no-snapshot','-gpu','swiftshader','-feature','-Vulkan') -PassThru -WindowStyle Hidden -RedirectStandardOutput "$base\out.log" -RedirectStandardError "$base\err.log"
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $nextReport = 0
    $state = 'starting emulator'
    while ($true) {
        if ($proc.HasExited -or $clock.Elapsed.TotalMinutes -ge $BootMinutes) {
            Get-Content "$base\out.log","$base\err.log" -Tail 12
            if ($proc.HasExited) { throw "Emulator exited with code $($proc.ExitCode). Logs in $base" }
            throw "Android did not finish booting within $BootMinutes minutes ($state). Logs in $base"
        }
        $state = 'waiting for adb'
        if ((& $env:ADB devices) -match "^$serial\s+device\b") {
            $state = 'Android starting'
            if ((& $env:ADB -s $serial shell getprop sys.boot_completed 2>$null) -eq '1') {
                $state = 'waiting for Package Manager'
                if ((& $env:ADB -s $serial shell pm path android 2>$null) -match '^package:') { break }
            }
        }
        if ($clock.Elapsed.TotalSeconds -ge $nextReport) {
            Write-Output "[$serial] $state ($([int]$clock.Elapsed.TotalSeconds)s)"
            $nextReport = $clock.Elapsed.TotalSeconds + 60
        }
        Start-Sleep -Seconds 5
    }
    Write-Output "Android ready after $([int]$clock.Elapsed.TotalSeconds)s"
    # Phone service may be absent on a fresh image. Airplane mode also covers cellular.
    & $env:ADB -s $serial shell cmd connectivity airplane-mode enable
    if ($LASTEXITCODE) { throw 'Could not enable airplane mode' }
    & $env:ADB -s $serial shell svc wifi disable
    if ($LASTEXITCODE) { throw 'Could not disable Wi-Fi' }
    if ((& $env:ADB -s $serial shell cmd connectivity airplane-mode) -ne 'enabled') {
        throw 'Test emulator is not in airplane mode'
    }
    & $env:ADB -s $serial install -t $apk
    if($LASTEXITCODE){throw 'Install failed'}
    node tests/android-device.cjs $serial $fixture
    if($LASTEXITCODE){throw 'Device smoke test failed'}
} finally {
    if ($proc -and !$proc.HasExited) {
        & $env:ADB -s $serial emu kill
        [void]$proc.WaitForExit(15000)
    }
    & $env:ADB -P $serverPort kill-server
    $env:ANDROID_ADB_SERVER_PORT = $oldPort
    $env:ADB_SERVER_SOCKET = $oldSocket
}
