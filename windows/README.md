# DePDF for Windows

[Download the Windows x64 installer](https://github.com/lupin-hash/depdf/releases/latest/download/DePDF-Setup.exe) or see the [desktop guide](DESKTOP.md) for installation, building from source and troubleshooting.

The old batch launcher is retired. Its archived release remains available for existing installations. Install the desktop app to receive future updates. Setup can suggest your previous installation location and leaves the old files and browser data intact.

The desktop app bundles the native PDF host in `windows/host.py`. The [release guide](RELEASE.md) covers the installer and signed update channel.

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
