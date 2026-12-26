# Windows native processing

For the Windows desktop application and graphical installer, see [DePDF Desktop](DESKTOP.md). The launcher instructions below apply to the older BAT distribution.

Double-click **DePDF-Windows.bat**. The first launch needs internet access to download private copies of Python 3.12.10 and PyMuPDF 1.28.2. The launcher verifies both archives with pinned SHA-256 checksums. If the Microsoft C++ runtime is missing, it checks the Microsoft installer signature and starts setup. Windows may request administrator approval for that prerequisite. No separate Python, pip or Node installation is needed to run DePDF.

Keep the console open while using the app. The **On-device · Windows** indicator confirms native processing. Close the console to stop the host. Run `DePDF-Windows.bat --check` for a setup and native self-test without opening a browser, or `DePDF-Windows.bat --fallback` for WebAssembly.

On first launch, choose or create a folder in the Windows folder picker and click **OK**. **Cancel** exits without changing the saved location. The launcher saves your choice in `%APPDATA%\DePDF\location.txt` and uses the `windows-v1` subfolder for installation and updates. Setup creates a **DePDF** shortcut on your Windows desktop. It opens the installed launcher, so you can move or delete the downloaded BAT. Existing saved locations are reused. Run `DePDF-Windows.bat --choose-folder` to select a different location. Previous files remain in place. It uses the first available loopback port in 48711–48720. Browser settings and cached unlocked copies are specific to that address. Use Settings to forget copies on the address where they were saved.

The source BAT recognizes this matching checkout. Developers can explicitly select edited local sources with `--local`. To distribute a single file, run `python tools/build-windows.py` and copy **dist/DePDF-Windows.bat**. It contains the matching UI, offline worker and host. The Windows workflow publishes a ZIP and checksum manifest alongside it on changes to main. Subsequent standalone launches check for compatible updates and retain the cached bundle if offline or if the new package fails validation.

One tab at a time can use the native process. Other tabs, missing or incompatible PyMuPDF, less than 1 GiB available physical memory at startup, or failed startup tests select WebAssembly. Static hosting and Android use the worker. A native error during processing never silently repeats a save in another engine. Reopen the original to retry. If the process has exited, reload the page. The native host uses ephemeral session IDs and a per-launch token. It removes temporary files on cancellation, tab exit or shutdown and checks for abandoned sessions at startup. A crashed browser may leave a session until host shutdown. As with the existing app, cached unlocked PDFs persist independently in IndexedDB.

## Regression checks

```powershell
npm.cmd ci
$env:CHROMIUM_PATH = "C:\Program Files\Google\Chrome\Application\chrome.exe"
python tests/analysis-engine.test.py
python tests/benchmark.test.py
python tests/windows-host.test.py
node --test tests/release-version.test.cjs
node --test tests/windows.cjs
npm.cmd run test:viewer
```

The synthetic benchmark generates its own encrypted inputs and deletes the temporary directory when done. It can run in CI without the private folder. The Windows browser suite runs both the native and forced-worker hosts.
