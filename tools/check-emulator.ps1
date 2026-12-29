# Run in the same PowerShell process as the headless Android test.
param([string]$EmulatorDirectory)
$root = $env:ANDROID_HOME
if (!$root) { $root = $env:ANDROID_SDK_ROOT }
if (!$root) { $root = 'D:\Applications\AndroidStudio' }
$dir = if ($EmulatorDirectory) { (Resolve-Path -LiteralPath $EmulatorDirectory).Path } else { Join-Path $root 'emulator' }
$backend = Join-Path $dir 'qemu\windows-x86_64\qemu-system-x86_64-headless.exe'
if (!(Test-Path -LiteralPath $backend)) { throw "Android emulator missing at $backend. Check ANDROID_HOME." }
$env:ANDROID_HOME = $root
$env:Path = "$dir;$dir\lib64;$dir\lib64\qt\lib;$env:Path"
if (!('DePdf.EmulatorErrors' -as [type])) {
    Add-Type -Namespace DePdf -Name EmulatorErrors -MemberDefinition '[DllImport("kernel32.dll")] public static extern uint SetErrorMode(uint mode);'
}
# Prevent loader dialogs during the probe, then restore the shell's error mode.
$previous = [DePdf.EmulatorErrors]::SetErrorMode(3)
try {
    $result = & $backend -version
    $status = $LASTEXITCODE
} finally {
    [void][DePdf.EmulatorErrors]::SetErrorMode($previous)
}
if ($status -ne 0) {
    throw ('QEMU startup failed (0x{0:X8}). Check the runtime dependencies in {1}. For missing DLLs try tests/android-emulator.ps1 -LocalRuntime.' -f $status,$dir)
}
Write-Output ($result | Select-Object -First 1)
