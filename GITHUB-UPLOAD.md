# Upload DePDF to GitHub

Use the existing [lupin-hash/depdf repository](https://github.com/lupin-hash/depdf). A regular push will no longer build or publish an Android APK once the updated workflows are on the branch. Windows jobs and CodeQL security checks can still run.

## First upload with GitHub Desktop

1. Sign in to GitHub Desktop with an account that can write to `lupin-hash/depdf` and update Actions workflows. If you only have read access, ask the owner to grant access or have them apply the update.
2. Choose **File → Clone repository → URL**. Enter `https://github.com/lupin-hash/depdf`. Choose a new empty location such as `D:\GitHub\depdf`. Select **Clone**. If you already have a clean clone, select `main` and pull the latest changes.
3. Choose **Repository → Show in Explorer**. Keep this window open. It is the destination.
4. In another Explorer window, open the supplied **GitHub-Upload** folder. If you received a ZIP, extract it first. Copy **all the items inside** the folder together, including `.github` and `.gitignore`. Paste them directly into the destination beside `package.json`. Merge matching folders and replace matching files. Keep the existing `.git` folder. The update contains only the changed and new files for the existing repository.
5. In GitHub Desktop, review **Changes**. Check that the paths include `.github/workflows/build-apk.yml` and `.github/workflows/codeql.yml` directly at the root. Stop if you see a nested `GitHub-Upload/`, unexpected deletions, documents, keys or generated binaries.
6. If direct commits to `main` are allowed, use the summary `Add Windows desktop support and make APK builds manual [skip ci]`. Choose **Commit to main**, then **Push origin**. The one-time skip also avoids publishing a legacy Windows launcher during this import. If required checks or branch rules apply, use a new branch and a pull request instead. Omit the skip marker so required checks can run. The older Windows launcher workflow can publish BAT assets on merge.
7. On GitHub, open **Code → .github → workflows → build-apk.yml** on `main`. Under `on:`, confirm only `workflow_dispatch:` appears. Check `codeql.yml` uses compile tasks instead of `assembleDebug`.

## Later uploads

1. Pull the latest `main` in GitHub Desktop. Edit the files in that clone or copy only the files you changed into their corresponding folders. The supplied update folder is a one-time snapshot.
2. Review the file list, enter a normal commit message, commit, and push. You don't need a skip marker to prevent APK builds. Avoid reusing older workflow files.
3. Check **Actions**. CodeQL may compile Java and Kotlin. Windows checks may build the desktop app. The existing **Update Windows Launcher** job can publish the legacy BAT/ZIP for matching changes. None of these packages an APK.

## Choose when to release

| Goal | GitHub Actions workflow | Result |
| --- | --- | --- |
| Publish an Android APK | **Build APK** → **Run workflow** → select `main` → leave version blank or enter a new version → **Run workflow** | Publishes a signed APK if Android signing secrets are configured. |
| Test Android only | **Android verification** → **Run workflow** | Builds a debug APK and runs the emulator test without publishing. |
| Test Windows | **Windows desktop** → **Run workflow** | Builds and tests the Windows installer. |
| Publish a Windows update | **Publish DePDF Desktop** → **Run workflow** | Requires the [one-time Windows release setup](windows/RELEASE.md) and a higher four-part version. |

Do not upload the ZIP itself, `dist`, `build`, `node_modules`, personal PDFs, the sibling `test` directory, passwords, Android keystores or the private Windows signing key. The included `windows/desktop/update-public.xml` is public and required. The source folder named `tests` contains automated checks and belongs in the repository.

Avoid running `GITHUB.bat` for this update. It offers a force-push path that can replace existing history.
