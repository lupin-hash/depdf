# Windows PowerShell. Only the public half of the key belongs in the checkout.
param([Parameter(Mandatory)][ValidateSet('initialize','sign','configure-github','verify')] [string]$Action)
$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot
$public=Join-Path $root 'windows\desktop\update-public.xml'
$vault=Join-Path $env:LOCALAPPDATA 'DePDF.Release'
$file=Join-Path $vault 'windows-update.dpapi'
$installer=Join-Path $root 'dist\DePDF-Setup.exe'
$manifest=Join-Path $root 'dist\desktop.txt'
Add-Type -AssemblyName System.Security
$rsa=New-Object System.Security.Cryptography.RSACryptoServiceProvider 3072
$rsa.PersistKeyInCsp=$false
try {
    if($Action -eq 'initialize' -and !(Test-Path $file)) {
        if(Test-Path $public) { throw 'An update identity already exists. Restore the original key.' }
        [void][IO.Directory]::CreateDirectory($vault)
        $encrypted=[Security.Cryptography.ProtectedData]::Protect($rsa.ExportCspBlob($true),$null,'CurrentUser')
        $stream=[IO.File]::Open($file,'CreateNew','Write','None')
        try { $stream.Write($encrypted,0,$encrypted.Length) } finally { $stream.Dispose() }
    }
    if($Action -eq 'verify') {
        $rsa.FromXmlString([IO.File]::ReadAllText($public))
    } else {
        if($env:DEPDF_UPDATE_KEY -and $Action -eq 'sign') {
            $rsa.ImportCspBlob([Convert]::FromBase64String($env:DEPDF_UPDATE_KEY))
        } else {
            $rsa.ImportCspBlob([Security.Cryptography.ProtectedData]::Unprotect([IO.File]::ReadAllBytes($file),$null,'CurrentUser'))
        }
        if($Action -eq 'initialize' -and !(Test-Path $public)) {
            [IO.File]::WriteAllText($public,$rsa.ToXmlString($false))
        }
        if($rsa.PublicOnly -or $rsa.ToXmlString($false) -cne [IO.File]::ReadAllText($public).Trim()) {
            throw 'The signing identity does not match the embedded public key.'
        }
    }
    if($rsa.KeySize -lt 3072) { throw 'RSA key too short' }
    if($Action -eq 'initialize') { Write-Output "Update identity ready. Windows-protected key in $file"; return }
    if($Action -eq 'configure-github') {
        [Convert]::ToBase64String($rsa.ExportCspBlob($true)) | gh secret set DEPDF_UPDATE_KEY --repo lupin-hash/depdf --env windows-release
        if($LASTEXITCODE) { throw 'Failed to set the GitHub environment secret.' }
        return
    }
    $version=[Reflection.AssemblyName]::GetAssemblyName($installer).Version.ToString()
    $digest=(Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash
    $message="$version $digest"
    $bytes=[Text.Encoding]::UTF8.GetBytes($message)
    if($Action -eq 'sign') {
        if($env:DEPDF_VERSION -and $version -ne $env:DEPDF_VERSION) { throw 'Unexpected installer version' }
        $signature=[Convert]::ToBase64String($rsa.SignData($bytes,'SHA256'))
        [IO.File]::WriteAllText($manifest,"$message $signature")
    }
    $parts=[IO.File]::ReadAllText($manifest).Trim().Split(' ')
    if($parts.Count -ne 3 -or "$($parts[0]) $($parts[1])" -cne $message -or !$rsa.VerifyData($bytes,'SHA256',[Convert]::FromBase64String($parts[2]))) {
        throw 'Invalid signed installer manifest'
    }
    Write-Output "Verified Windows update $version"
} finally { $rsa.Dispose() }
