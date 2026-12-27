# DePDF for Windows

## Using the app

See the [release guide](RELEASE.md) for signed automatic updates, GitHub automation and isolated platform testing.

[Download DePDF-Setup.exe](https://github.com/lupin-hash/depdf/releases/latest/download/DePDF-Setup.exe) for Windows 11 x64 with .NET Framework 4.8 or later. The update manifest is signed. The installer lacks an Authenticode signature, so Windows may show an unknown publisher.

1. Open **DePDF-Setup.exe**. Browse to a writable parent folder. Setup creates **DePDF Desktop** inside it and registers DePDF for the current user. Choose a short local path. Existing EXE installations retain their path. A legacy BAT location is suggested for first installation if available.
2. Open **DePDF** on the Desktop or Start menu. If an unrelated shortcut or the old BAT owns that name, use **DePDF Desktop**. The BAT and its data remain separate. The EXE does not import browser or Android data.
3. Open an authorized PDF and enter its password if prompted. From the viewer's options menu use **Unlock** to save a decrypted copy, or **Analyze** and then **Clean PDF**. For batches, review the individual options before analyzing. Confirm the output name and choose a folder. Existing names receive numeric suffixes. Check your results before sharing. Removal of every watermark or identifying detail is not guaranteed.
4. Click **X** to hide DePDF in the Windows system tray. PDF processing continues. Click the tray icon or launch DePDF again to restore the window. To stop processing and quit, right-click the tray icon and choose **Exit DePDF**. Completed copies stay in the selected folder. If the engine stops, reopen the original after restarting. A failed export is never automatically rerun. The **On-device · Windows** label indicates native processing. Use **DePDF.exe --fallback** for the bundled WebAssembly engine. Low available memory or a failed native startup check can also select WebAssembly.
5. Use **Make it yours** to forget cached unlocked documents. Use **Settings → Apps → Installed apps → DePDF → Uninstall** to remove the program and optionally its private viewer profile. Exit DePDF from the tray before uninstalling. Shared Microsoft runtimes and legacy files are retained.

The installed app checks for updates at startup, when it goes online and every four hours. Choose **Update now** to download the verified release or **Later** to keep working. The update button stays below **Work in batches** and **Make it yours**. After the download finishes, save your work and choose **Exit and install** or use **Exit and install update** in the tray menu. Reopen DePDF after installation.

The full **dist\desktop** folder also runs directly. Keep all adjacent files. The app uses WinForms, WebView2 and embedded CPython 3.12.10 with PyMuPDF 1.28.2. Setup checks WebView2 and the Visual C++ x64 runtime and obtains missing prerequisites from Microsoft with Authenticode verification. That step needs internet and may request elevation. If declined, install the missing Microsoft component and rerun Setup. Startup and PDF work are local after setup.

## Implementation

The desktop page uses the WebView2 virtual host https://depdf.invalid with a dedicated profile under %LOCALAPPDATA%\DePDF.Desktop\Profile. API fetches to https://api.depdf.invalid are intercepted by the shell. Only the trusted main page may issue the supported operations. The shell supplies the native launch secret to an isolated, no-console host over redirected stdin. It forwards session-bound API calls only to the validated ephemeral IPv4 loopback endpoint. Desktop mode refuses static requests on that endpoint. Browser and BAT clients retain their existing same-origin API. No host objects or process commands are available to the page.

Closing stdin signals shutdown. Windows pipe polling avoids a blocked read during worker creation. A kill-on-close job contains the host and its worker. Normal shutdown removes temporary sessions. The next native start reclaims abandoned session directories under %LOCALAPPDATA%\DePDF\jobs-v1. The private viewer profile stores preferences and IndexedDB unlocked copies independently. Exports use the selected directory and a temporary sibling followed by a non-overwriting move. Abrupt power loss or a forced kill during the final write can leave a .part file there.

## Build and test

Run from the inner checkout root on Windows x64 with the Windows .NET Framework compiler, Python 3.10 or newer, Node 22+ and Chrome. The desktop builder verifies the pinned NuGet, Python and PyMuPDF archives in build\exe. The generated dist\desktop directory is replaced on a full build. Keep personal files outside build and dist.

~~~powershell
python -m venv build\checks
$env:DEPDF_PYTHON = (Resolve-Path build\checks\Scripts\python.exe).Path
$env:Path = (Split-Path $env:DEPDF_PYTHON) + ';' + $env:Path
python -m pip install pymupdf==1.28.2 psutil
npm.cmd ci
$env:CHROMIUM_PATH = 'C:\Program Files\Google\Chrome\Application\chrome.exe'
python tools/build-desktop.py
node tests/desktop.cjs
python tests/analysis-engine.test.py
python tests/windows-host.test.py
node --test tests/release-version.test.cjs
node --test tests/windows.cjs
npm.cmd run test:viewer
~~~

The build includes an RSA update verifier test and a packaged native self-test. The desktop test runs the real installer and shell with a unique DEPDF_TEST_HOME, redirected shortcuts, synthetic inputs, automated folder choices and a temporary WebView2 debugging port. Run it on an interactive Windows desktop. Do not set those environment overrides for normal use. CI builds unsigned artifacts separately from Android.

## Updates and distribution

The installed application includes the public key for free signed updates. The live channel needs a GitHub release before updates can be delivered. See [the release guide](RELEASE.md). Paid Windows publisher signing is deferred. Setup uses a rollback journal for caught installation failures. Abrupt power loss and defects discovered after installation are outside this rollback mechanism.

## Initial 1.0.0.0 verification record

Windows 11 x64, Node 24.19.0, WebView2 159.0.4402.78, private runtime PyMuPDF 1.28.2. All 90 payload entries matched the publish folder. The private benchmark directory was excluded.

- Passed the handoff regression commands after npm ci. The engine ran 17 tests, the host 4, release versioning 13, Windows browser modes 3 and viewer 26 including the suite. The viewer uses simulated Android integration.
- Installed in a custom folder with spaces using isolated registry and shortcut locations. Launched the installed EXE from both .lnk files and confirmed the Windows engine. Verified missing and incorrect passwords, preview, analysis, clean, unlock, cancelled folder choice, duplicate names and independent reopen. Confirmed two same-name batch outputs from plain and encrypted sources with a per-file text removal override.
- Confirmed single-instance behavior, a remembered upgrade path, forced installation failure with restoration, persistent browser storage, cached reopening, forget copies, forced offline engine, a terminated host with worker and socket cleanup, stale job cleanup, and uninstall preserving an unrelated PDF. Installer tests used the same version for repair and rollback. Update verifier tests used a temporary RSA key.
- The desktop test was run in stages while correcting fixture creation and timing. A first clean finished before the close message arrived. Retested the published EXE with a preloaded close sender on a 111-page fixture. No final output, worker, session or listening socket remained. The combined CI script has not been run end to end since those test changes.
- Folder choices and cancellation were automated. The real folder dialogs, live user shortcuts, clean-machine prerequisite downloads, denied elevation, network-disconnected OS, low-memory hardware, publisher-signed feed, hosted CI and Android device/APK were not exercised.
