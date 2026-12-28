# Building the Windows installer

Use a clean checkout on Windows x64. Install Python 3.12 or later with pip, the .NET Framework 4.x compiler and [Inno Setup 6](https://jrsoftware.org/isinfo.php) with Italian translations. Run as an ordinary user from the repository root.

~~~powershell
py -3.12 packaging/build_windows.py
~~~

The script downloads the official [Python 3.14.11 Windows x64 embeddable distribution](https://www.python.org/downloads/release/python-31411/) and verifies its SHA-256. It installs Windows wheels pinned by hash in `windows.lock` into a temporary directory, builds the bridge and indicator and copies the files listed in `APP`. The interpreter uses an isolated module search path. Optional speech recognition, OCR packages and model files are excluded.

For a network-free build, pass `--offline C:\BuildCache` with the official `python-3.14.11-embed-amd64.zip` at the top level and all pinned wheels in `wheelhouse` beneath it. Never use a personal virtual environment or an existing installation as the payload.

The default `dist` directory contains the installer, its checksum and a separate manifest of the installed payload. The installer is unsigned. Builds can vary due to timestamps and compiler versions. The checksum applies only to the exact artifact released.

## Before releasing

1. Review the source diff, the allowlist, package licenses and every entry of `payload.sha256`. Keep local configuration, logs and model weights out of the release.
2. Run the [regression checks](../CONTRIBUTING.md#local-checks). Install on a disposable account, inspect Start menu and app registration and verify every installed payload hash.
3. Launch through the included Python runtime. Check English and Italian, the local PC report without a model, session cancellation and the OpenAI consent gate. Close the browser tab and check that the runtime exits.
4. Remove the app through Windows and check that the program folder and shortcuts are gone. Verify the public download against the published checksum.
