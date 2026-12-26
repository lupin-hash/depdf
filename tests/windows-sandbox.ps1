# On a PC with Windows Sandbox enabled, start a fresh guest with only Setup and this test.
param([switch]$Guest)
$ErrorActionPreference='Stop'
if(!$Guest){
    if(!(Get-Command WindowsSandbox.exe -ErrorAction SilentlyContinue)){
        throw 'This test requires Windows Sandbox on a supported Windows edition.'
    }
    $root=Split-Path $PSScriptRoot
    $dir=Join-Path $root ('build\sandbox-'+[guid]::NewGuid().ToString('N'))
    [void][IO.Directory]::CreateDirectory($dir)
    Copy-Item -LiteralPath "$root\dist\DePDF-Setup.exe",$PSCommandPath -Destination $dir
    $source=[Security.SecurityElement]::Escape($dir)
    $config=Join-Path $dir 'test.wsb'
    @"
<Configuration>
  <ClipboardRedirection>Disable</ClipboardRedirection>
  <MappedFolders><MappedFolder><HostFolder>$source</HostFolder><SandboxFolder>C:\DePDFTest</SandboxFolder><ReadOnly>true</ReadOnly></MappedFolder></MappedFolders>
  <LogonCommand><Command>powershell.exe -NoProfile -NoExit -File C:\DePDFTest\windows-sandbox.ps1 -Guest</Command></LogonCommand>
</Configuration>
"@ | Set-Content $config -Encoding utf8
    Start-Process WindowsSandbox.exe -ArgumentList ('"'+$config+'"')
    return
}
if($env:USERNAME -ne 'WDAGUtilityAccount'){throw 'Guest test is restricted to Windows Sandbox'}
$env:DEPDF_TEST_HOME=Join-Path $env:LOCALAPPDATA 'DePDF Sandbox Test'
[void][IO.Directory]::CreateDirectory($env:DEPDF_TEST_HOME)
$env:PATH="$env:SystemRoot\System32;$env:SystemRoot"
$setup=Start-Process 'C:\DePDFTest\DePDF-Setup.exe' -ArgumentList '--test' -PassThru -Wait
if($setup.ExitCode){Get-Content "$env:DEPDF_TEST_HOME\errors.txt";throw 'Fresh installation failed'}
$dir=Join-Path $env:DEPDF_TEST_HOME 'Custom Folder\DePDF Desktop'
& "$dir\runtime\python.exe" -I -B "$dir\windows\host.py" --check
if($LASTEXITCODE){throw 'Installed engine failed'}
foreach($folder in 'Desktop','Programs'){
    $app=Start-Process "$env:DEPDF_TEST_HOME\$folder\DePDF.lnk" -PassThru
    Start-Sleep -Seconds 25
    $app.Refresh()
    if($app.HasExited -or !$app.MainWindowHandle -or !$app.Responding){throw 'No responsive application window'}
    if(!(Test-Path "$env:DEPDF_TEST_HOME\port")){throw 'No host'}
    if(!$app.CloseMainWindow() -or !$app.WaitForExit(20000)){throw 'Shutdown failed'}
}
Set-Content "$dir\keep.pdf" 'Unrelated sentinel'
Start-Process "$dir\Remove.exe" -ArgumentList '--uninstall' -Wait
$limit=(Get-Date).AddSeconds(90)
while((Test-Path "$env:DEPDF_TEST_HOME\Programs\DePDF.lnk") -and (Get-Date) -lt $limit){Start-Sleep 1}
if((Test-Path "$dir\DePDF.exe") -or !(Test-Path "$dir\keep.pdf")){throw 'Uninstall failed'}
'PASS fresh guest install, native engine, shortcut launches, shutdown and uninstall'
