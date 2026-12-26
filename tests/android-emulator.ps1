# Disposable Android 36 AVD. No existing virtual device or physical phone is modified.
param([int]$Port=5582)
$ErrorActionPreference='Stop'
Set-Location (Split-Path $PSScriptRoot)
$env:ADB=Join-Path $env:ANDROID_HOME 'platform-tools\adb.exe'
$emulator=Join-Path $env:ANDROID_HOME 'emulator\emulator.exe'
$apk=(Resolve-Path 'dist\DePDF-debug.apk').Path
$serial="emulator-$Port"
if((& $env:ADB devices) -match "^$serial\s") {throw 'Test port is occupied'}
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
hw.ramSize=1536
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
$proc=Start-Process -FilePath $emulator -ArgumentList @('-avd','DePDF','-port',$Port,'-no-window','-no-boot-anim','-no-audio','-no-snapshot','-gpu','swiftshader') -PassThru -WindowStyle Hidden -RedirectStandardOutput "$base\out.log" -RedirectStandardError "$base\err.log"
try {
    $until=(Get-Date).AddMinutes(12)
    do {
        Start-Sleep -Seconds 5
        if($proc.HasExited -or (Get-Date) -gt $until){
            Get-Content "$base\out.log","$base\err.log" -Tail 12
            throw 'Test emulator did not boot'
        }
    } until ((& $env:ADB -s $serial shell getprop sys.boot_completed 2>$null) -eq '1')
    & $env:ADB -s $serial shell svc wifi disable
    & $env:ADB -s $serial shell svc data disable
    & $env:ADB -s $serial install -t $apk
    if($LASTEXITCODE){throw 'Install failed'}
    node tests/android-device.cjs $serial $fixture
    if($LASTEXITCODE){throw 'Device smoke test failed'}
} finally {
    if(!$proc.HasExited) { & $env:ADB -s $serial emu kill }
}
