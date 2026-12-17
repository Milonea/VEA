# VEA install and run guide (English)

[한국어](INSTALL.ko.md)

This guide lets you install VEA, make a first rough cut, activate a license and fix problems on your own, without contacting the seller. Each step ends with a check. When an error shows a code, run `vea recover <code>` or find the same code under [Troubleshooting](#troubleshooting).

<!-- step: requirements -->
## 1. Requirements

- macOS 13 or later (Apple Silicon/Intel) or Windows 10/11 64-bit
- Python 3.11 or later
- FFmpeg and FFprobe (media analysis and audio extraction)
- Optional: faster-whisper for local transcription (installer option)
- At least 5 GiB free on the disk that holds the workspace

Check: `python3 --version` (Windows: `py -3 --version`) and `ffmpeg -version` run in a terminal.

<!-- step: install -->
## 2. Install

Run from the installer folder downloaded from the store page (or a copy of the public repository).

```sh
# macOS (add --with-whisper to install the transcription engine)
sh engine/scripts/install-macos.sh --with-whisper
source engine/.venv-macos/bin/activate
```

```powershell
# Windows PowerShell (CPU transcription profile; add -WithCuda for an NVIDIA GPU)
powershell -ExecutionPolicy Bypass -File engine\scripts\install-windows.ps1 -WithWhisper
& engine\.venv-windows\Scripts\Activate.ps1
```

The installer runs `vea setup check` at the end.

Check: `vea --version` prints a version. Windows CUDA setup is in the [Windows production guide](WINDOWS_PRODUCTION.md) (Korean).

<!-- step: setup-check -->
## 3. Environment check

```sh
vea setup check --lang en
```

Checks the Python version, FFmpeg/FFprobe and whether they run, the transcription engine, the workspace, free disk space, write access to the license folder, and the license. Any `[FAIL]` ends with exit code 2 and the fix for each error right below. `[WARN]` only limits some features. For machine-readable output use `vea setup check --json` (contract `vea-setup-check-v1`). Set `VEA_LANG=en` to get English guidance by default.

Check: the last line is `All required checks passed` or `Required checks passed (some features limited)`.

<!-- step: license -->
## 4. Activate a trial or purchased license

The release build sold on the store checks the license before processing commands. The public source build needs no license.

1. Sign up for a trial or buy on the store page; the license file (`.json`) is e-mailed automatically. There is no seller approval step.
2. If checkout asks for a device code, enter the value of `vea license machine-code`. It is a hash of hardware details and contains no name or address.
3. Activate with the file you received. Activation only checks the signature on this computer; it does not use the network.

```sh
vea license activate <license file>
vea license status --lang en
```

4. After activation VEA runs without internet. Each run re-checks signature, expiry, device and clock from local files only.
5. When the trial ends (`LICENSE_EXPIRED`), run `vea license activate` again with the purchased license file. Project files are unchanged, so continue with `vea resume <project>`.

Check: `vea license status --lang en` shows something like `License: standard activated (offline re-verification)`.

<!-- step: sample -->
## 5. First run with the sample project

```sh
vea sample create <new folder>
cd <new folder>
vea prepare --source sample_source.mkv --instructions-file instructions.txt --project-dir project --transcribe-streams 1 --output-streams 1
```

`vea sample create <new folder> --run` creates and runs it in one step. The sample clip is an 8-second synthetic video with two audio tracks made from FFmpeg test signals, not real footage. A non-empty folder is never overwritten (`SAMPLE_TARGET_NOT_EMPTY`).

Check: `project/04_ROUGHCUT/roughcut.xml` exists and the last line reports that automatic checks passed. `vea report project` shows each stage. Importing the XML into Premiere shows three joined ranges (0–2 s, 3–5 s, 6–8 s).

<!-- step: first-project -->
## 6. Run with your own media

```sh
vea receive --source <source video> --instructions-file <request.txt> --project-dir <project folder>
```

The full flow is in the [editor guide](EDITOR_GUIDE.md) (Korean). VEA never overwrites or deletes source media or existing sequences.

<!-- step: diagnostics -->
## 7. Create a diagnostics bundle (with consent)

Use this only when you cannot fix a problem yourself. VEA never sends diagnostics anywhere. It only creates a local ZIP; you review it and decide whether to send it.

```sh
vea diagnostics export --output <diagnostics.zip> --project-dir <project folder> --lang en
```

1. It first lists what is included and excluded. Without consent no file is created (`DIAGNOSTICS_CONSENT_REQUIRED`). Answer `y` in the terminal or pass `--yes` to record consent.
2. Excluded by default: source video, audio, images and Premiere projects (always), client requests (always), transcripts and subtitles (by default), user name, host name and absolute paths (masked), e-mail addresses (always masked).
3. Included: an environment summary (OS, Python, VEA version), environment check results, license state (license ID hashed), project stage names, statuses, error kinds (exception names) and validation issue codes. Error sentences themselves can hold paths or transcript text, so they are left out.
4. If transcripts are really needed, choose `--include-transcripts` yourself. Even then only `.srt`, `.vtt` and `.json` files directly inside the `07_TRANSCRIPTS` folder are added; client request folders (any letter case) and parsed requests never are. `--include-paths` stops masking transcript file names and user and host names. The choice is recorded in the bundle's consent record.
5. An existing file with the same name is never overwritten (`DIAGNOSTICS_OUTPUT_EXISTS`).

Check: `diagnostics.json` in the ZIP (contract `vea-diagnostics-bundle-v1`) lists included files with hashes, excluded items and the consent record.

<!-- step: troubleshooting -->
## Troubleshooting

List every error code with `vea recover --list --lang en`; `vea recover <code> --lang en` prints the same guidance as below. If a problem remains, create the diagnostics bundle from step 7.

### PYTHON_VERSION_UNSUPPORTED

**Python is too old** — VEA runs on Python 3.11 or later only.

1. Install Python 3.11 or later from python.org.
2. Run the installer script (install-macos.sh or install-windows.ps1) again.
3. Check again with `vea setup check`.

### FFMPEG_MISSING

**FFmpeg was not found** — ffmpeg, needed for media analysis and audio extraction, is not on PATH.

1. Install it: macOS `brew install ffmpeg`, Windows `winget install Gyan.FFmpeg`.
2. Open a new terminal and confirm `ffmpeg -version` runs.
3. Check again with `vea setup check`.

### FFPROBE_MISSING

**FFprobe was not found** — ffprobe, needed for stream analysis, is not on PATH. It usually ships with FFmpeg.

1. Install the full FFmpeg distribution (same as FFMPEG_MISSING).
2. Open a new terminal and confirm `ffprobe -version` runs.
3. Check again with `vea setup check`.

### FFMPEG_NOT_RUNNABLE

**FFmpeg cannot run** — The ffmpeg file exists but failed to run (permissions, damage, or a security block).

1. Run `ffmpeg -version` in a terminal to see the error.
2. On macOS, allow it in System Settings > Privacy & Security if blocked.
3. Reinstall FFmpeg, then run `vea setup check`.

### TRANSCRIBER_NOT_INSTALLED

**Local transcription engine is not installed** — faster-whisper is missing, so automatic transcription is unavailable. Rough cuts and XML still work.

1. macOS: run `engine/scripts/install-macos.sh --with-whisper`.
2. Windows: run `engine/scripts/install-windows.ps1 -WithWhisper` (add `-WithCuda` for an NVIDIA GPU).
3. Confirm the warning is gone in `vea setup check`.

### WORKSPACE_UNRESOLVED

**No video workspace is connected** — No default project folder is set. Pass `--project-dir` to each command instead.

1. Preview a workspace manifest with `vea workspace init <folder>`.
2. Or pass `--project-dir` to each command.
3. Check again with `vea setup check`.

### DISK_SPACE_LOW

**Low disk space** — The disk holding the workspace has less than 5 GiB free.

1. Free space or use a larger disk for the workspace.
2. Do not delete source media.
3. Check again with `vea setup check`.

### WRITE_PERMISSION_DENIED

**Cannot write to a folder** — VEA lacks permission to create files in the workspace or license folder.

1. Check folder permissions (read-only disk, locked sync folder).
2. Choose a writable folder as the workspace.
3. Check again with `vea setup check`.

### LICENSE_MISSING

**No activated license** — No license has been activated on this computer.

1. Save the license file (.json) from the purchase or trial email.
2. Run `vea license activate <license file>`.
3. Check with `vea license status`.

### LICENSE_FILE_INVALID

**License file format is wrong** — The file is truncated or is not a license file.

1. Save the original attachment again without editing it.
2. Download a fresh copy with 'Resend license' on the purchase page.
3. Run `vea license activate <license file>` again.

### LICENSE_SIGNATURE_INVALID

**License signature does not match** — The license content was changed or damaged.

1. Replace it with the original, unedited license file.
2. Download a fresh copy from the purchase page and run `vea license activate` again.

### LICENSE_UNTRUSTED_KEY

**License key is not trusted by this build** — The license is from another seller or a sandbox, or this is the public source build.

1. Make sure you installed the release build from the store page.
2. Use sandbox licenses only with the sandbox setup.
3. Check again with `vea license status`.

### LICENSE_PRODUCT_MISMATCH

**License is for another product** — This license is not for VEA.

1. Find the VEA license file in the purchase email and run `vea license activate`.

### LICENSE_NOT_YET_VALID

**License is not valid yet** — Its start time has not arrived, or the system clock is behind.

1. Set the system date, time and time zone automatically.
2. After the start time, check again with `vea license status`.

### LICENSE_EXPIRED

**License expired** — The trial or license period has ended. Your project files are unchanged.

1. Buy on the store page; the purchased license file arrives by email.
2. Activate it with `vea license activate <purchased license file>`.
3. Continue existing projects with `vea resume <project>`.

### LICENSE_VERSION_NOT_COVERED

**This update is beyond your purchased versions** — The installed VEA is newer than the highest version your license covers.

1. Reinstall a version your license covers, or
2. get an upgrade license from the store page and run `vea license activate`.

### LICENSE_MACHINE_MISMATCH

**License is for another computer** — The license or activation record is bound to another computer (copied folder, hardware change).

1. Get this computer's code with `vea license machine-code`.
2. Reissue the license for the new code with 'Change device' on the store page.
3. Run `vea license activate <new license file>`.

### LICENSE_CLOCK_ROLLBACK

**System clock moved backwards** — The clock is more than 24 hours earlier than the last check.

1. Set the system date and time automatically.
2. Check again with `vea license status`.

### LICENSE_ACTIVATION_TAMPERED

**Activation record is damaged** — installation.json in the license folder is damaged, or its activation record does not match the license.

1. Run `vea license activate <license file>` again with the original license file (writes a new record).

### LICENSE_DOWNGRADE_REFUSED

**A purchased license is not replaced by a trial** — A valid purchased license is already activated.

1. Nothing to do. Check the purchased license with `vea license status`.

### LICENSE_INSTALL_BUSY

**Another VEA run is writing the license** — A license activation or check is running in another window or job. The installed license is unchanged.

1. Wait until the other VEA run finishes.
2. Run `vea license activate <license file>` again.

### SAMPLE_TARGET_NOT_EMPTY

**Sample folder is not empty** — To avoid overwriting files, only a new or empty folder is used.

1. Run `vea sample create <new folder>` with a new folder name.

### DIAGNOSTICS_CONSENT_REQUIRED

**Consent is needed to export diagnostics** — No diagnostics file is created without consent. Only a preview was shown.

1. Review the included and excluded items shown.
2. If you agree, run again with `--yes`.

### DIAGNOSTICS_OUTPUT_EXISTS

**Diagnostics file already exists** — Existing files are never overwritten.

1. Pass a different file name to `--output`.

### UNEXPECTED_ERROR

**Unexpected error** — The command stopped on an unclassified error. Completed checkpoints and source media are unchanged.

1. Check the environment with `vea setup check`.
2. Run the same command again or continue with `vea resume <project>`.
