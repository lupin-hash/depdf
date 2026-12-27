# Windows release operator guide

## Current channel

The installed Windows x64 build 1.0.0.2 trusts the RSA public key in windows/desktop/update-public.xml. The 1.0.0.0 test build did not contain a publisher key. Install the new Setup manually once to opt into future desktop updates. Running directly from dist\desktop skips updates.

Each installed launch checks https://github.com/lupin-hash/depdf/releases/download/windows-desktop/desktop.txt in the background. It verifies the signed manifest before prompting. Choosing Update now rechecks the offered version before downloading. Interrupted downloads can resume from a partial file tied to the signed digest. The title-bar X hides the window and keeps jobs running. Use Exit and install to quit and apply the update. It verifies the downloaded bytes before staging and again under a read lock at shutdown. Setup waits for the desktop application to exit and reuses the registered installation path. Invalid or unavailable releases leave the existing install usable. An unavailable network does not block PDF work.

The manifest is one ASCII line with three space-separated fields. These are the four-part version, uppercase SHA-256 of the complete installer, and a base64 RSA PKCS#1 v1.5 SHA-256 signature of the first two fields joined with one space. This signature authenticates updates. Windows will still show an unknown publisher on the initial installer because Authenticode signing is deferred.

## One-time GitHub activation

The local update identity is already initialized. The private key is protected by Windows DPAPI for the current user at %LOCALAPPDATA%\DePDF.Release\windows-update.dpapi. Keep this account and key safe. That file alone will not restore access in another Windows account. Keep the public key in source control. Never commit the private key, paste it into chat, include it in an artifact or replace the public key without planning a migration.

1. A maintainer of lupin-hash/depdf must review and merge the release workflow and matching sources on main. Protect main, the workflow and environment from unreviewed changes.
2. Create the **windows-release** GitHub environment. Restrict deployments to main and add reviewer approval where available. The rolling release requires editable release assets. The workflow will fail on immutable channel assets.
3. From the same Windows account that initialized the key, authenticate GitHub CLI with repository environment secret management rights. After approving the destination and the workflow, use the command below. It sends only the update-signing key to the designated environment through standard input. Do not run this on an untrusted checkout.

~~~powershell
powershell.exe -NoProfile -File tools/desktop-release.ps1 configure-github
~~~

4. Dispatch **Publish DePDF Desktop** from main with a new version such as 1.0.0.3. The workflow builds and tests on a fresh Windows runner, signs and verifies the candidate, then exercises an actual installed upgrade before publishing. The versioned windows-desktop-<version> archive and the rolling windows-desktop release are stable releases kept off Latest. The workflow also refreshes only DePDF-Setup.exe on the latest Android release. Manual Build APK runs verify the signed Windows installer and include it alongside the APK on Latest. Both workflows share a release queue. Ordinary pushes do not build APKs. The installer is uploaded before the manifest. A transient mismatch is rejected. If the archive succeeds but the channel upload fails, repair the channel with the same verified assets or dispatch a higher version.

This is a manual release trigger. Routine pushes can run the build checks without publishing. No existing APK or BAT asset is used for Windows updates.

## Reproduce locally

Use Windows PowerShell for key operations. Run from the project root after npm ci. The private key is needed for signing only. Anyone with the checkout can build and verify. The builder replaces dist\desktop on a full build.

~~~powershell
$env:DEPDF_VERSION='1.0.0.1'
python tools/build-desktop.py
Copy-Item dist/DePDF-Setup.exe build/exe/previous.exe
$env:DEPDF_VERSION='1.0.0.2'
python tools/build-desktop.py
powershell.exe -NoProfile -File tools/desktop-release.ps1 sign
powershell.exe -NoProfile -File tools/desktop-release.ps1 verify
node tests/windows-update.cjs
~~~

The test uses a private temporary path, isolated registry key, restricted child PATH and a local HTTP feed. The signing key is never relaxed during the test. Normal installations use only the hardcoded HTTPS channel. Keep desktop.txt paired with its exact Setup. Rerun signing after rebuilding or adding Authenticode.

## Additional platform checks

**Windows Sandbox** — On a compatible Windows installation with Sandbox enabled, run tests\windows-sandbox.ps1 from PowerShell. It maps a new read-only directory containing only Setup, the test script and Sandbox configuration. It allows networking for missing Microsoft prerequisites. The guest performs a new installation with isolated shortcuts and a custom location, checks the native runtime, starts the app twice and uninstalls. Read the result in the guest before closing it. This is separate from the restricted-PATH test.

**Android** — Sync with npm.cmd run sync:android, build :app:assembleDebug with JDK 21 and Gradle 8.14.3 and copy app\build\outputs\apk\debug\app-debug.apk to dist\DePDF-debug.apk. On Windows set ANDROID_HOME to a full SDK with API 36, build tools, emulator, platform-tools and the Android 36 Google Play x86_64 image. Run tests\android-emulator.ps1 with PowerShell 7 after building dist\desktop. It creates a disposable AVD under build, installs only on that emulator, disables its Wi-Fi and mobile data, and exercises an encrypted synthetic document using the debug WebView. No Android publisher keystore is required. This debug APK is not a public Android release.

## Verification of 1.0.0.2

- Rebuilt the Windows application and installer with the public update key. Both the signing script and a second public-key-only check verified desktop.txt. Checked all 90 payload files and both published checksums.
- Ran an actual isolated installation of 1.0.0.1. It rejected a bad signature before download and rejected a corrupted installer. The verified local 1.0.0.2 update waited until close, installed in place, and relaunched with native processing when the feed was unavailable. Uninstall retained an unrelated PDF. The restricted PATH excluded developer tools. The low-memory run also reached the WebAssembly UI.
- Validated four GitHub workflows with actionlint. No workflow was dispatched remotely, no release was published and no signing credential was uploaded. The active GitHub account had read permission only.
- Built the Android debug APK with SDK 36, JDK 21 and Gradle 8.14.3. Android apksigner verified the v2 signature. All 20 shared web files matched byte for byte. The Gradle unit test task reported NO-SOURCE. The disposable Android 36 Google Play x86_64 emulator passed install, AndroidBridge detection, WebAssembly startup, wrong-password rejection, unlock, page preview and analysis. Wi-Fi was off. The phone service was unavailable and an Ethernet interface remained, so complete device network isolation was not established. No physical device or Android production signature was tested.
- A pristine Windows guest was not available on this Windows 11 Home host. The restricted-PATH run used the machine's existing WebView2 and Visual C++ runtimes. Missing prerequisite downloads, denied elevation and a new Windows guest remain unverified.
