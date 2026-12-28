"""Build the x64 installer from an explicit set of source files. Run on Windows."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PYTHON_ZIP = "python-3.14.11-embed-amd64.zip"
PYTHON_URL = "https://www.python.org/ftp/python/3.14.11/" + PYTHON_ZIP
PYTHON_SHA = "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"
APP = """
LICENSE THIRD_PARTY_NOTICES.md
index.html app.css app.js voce_portatile.js uscita_locale.js
jarvis.py agente_pc.py ascolto_pc.py catalogo_pc.py clic_visivo.py desktop.py
diagnostica.py dialogo_locale.py duplex_locale.py haru_locale.py haru_motore.py
motore_c.py navigazione_visiva.py openai_live.py provider_modelli.py puntatore_pc.py
sessione_visiva.py turni.py voce_portatile.py
DesktopBridge.exe IndicatorePC.exe
""".split()


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def compiler():
    for path in [shutil.which("iscc.exe"),
                 Path(os.environ["LOCALAPPDATA"]) / "Programs/Inno Setup 6/ISCC.exe",
                 Path(os.environ["ProgramFiles(x86)"]) / "Inno Setup 6/ISCC.exe"]:
        if path and Path(path).is_file():
            return str(path)
    raise RuntimeError("Install Inno Setup 6 or add ISCC.exe to PATH.")


def build(out, local):
    iscc = compiler()
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="jarvis-build-") as tmp:
        base = Path(tmp)
        stage = base / "payload"
        runtime = stage / "runtime"
        package = (local or base) / PYTHON_ZIP
        if not local:
            urllib.request.urlretrieve(PYTHON_URL, package)
        if digest(package) != PYTHON_SHA:
            raise RuntimeError("Embedded Python checksum mismatch")
        with zipfile.ZipFile(package) as archive:
            archive.extractall(runtime)
        (runtime / "python314._pth").write_text("python314.zip\n.\npackages\n..\n", "ascii")
        packages = base / "wheels"
        pip = [sys.executable, "-I", "-m", "pip", "--isolated", "install",
               "--disable-pip-version", "--no-cache-dir", "--require-hashes",
               "--only-binary=:all:", "--no-compile", "--ignore-installed",
               "--platform", "win_amd64", "--python-version", "3.14", "--abi", "cp314",
               "--implementation", "cp", "--target", str(packages), "-r", str(HERE / "windows.lock")]
        if local:
            pip.extend(["--no-index", "--find-links", str(local / "wheelhouse")])
        subprocess.run(pip, check=True)
        for directory in packages.glob("*.dist-info"):
            if not any(f.is_file() for f in directory.rglob("*")
                       if f.name.lower().startswith(("licen", "copying"))):
                raise RuntimeError(f"License missing for {directory.name}")
        shutil.copytree(packages, runtime / "packages",
                        ignore=shutil.ignore_patterns("bin", "Scripts", "__pycache__", "*.pyc"))
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(ROOT / "build.ps1")],
                       check=True, cwd=ROOT)
        for name in APP:
            source = ROOT / name
            if source.is_symlink() or source.resolve().parent != ROOT:
                raise RuntimeError("Unexpected source link")
            shutil.copyfile(source, stage / name)
        for name in ("jarvis.ico", "launch.pyw"):
            shutil.copyfile(HERE / name, stage / name)
        subprocess.run([str(runtime / "python.exe"), "-I", "-B", "-c",
                        "import jarvis, aiohttp, PIL.Image, ssl; assert (jarvis.BASE/'DesktopBridge.exe').is_file()"],
                       check=True, cwd=stage)
        for f in stage.rglob("*"):
            if f.is_file() and (f.name.startswith(".env") or f.name.lower() in {"direct_url.json", ".git"}
                                or f.suffix.lower() in {".pdb", ".key", ".log", ".pyc", ".pfx", ".sqlite", ".db"}):
                raise RuntimeError("Unexpected file in package: " + f.name)
        manifest = [digest(f) + "  " + f.relative_to(stage).as_posix()
                    for f in sorted(stage.rglob("*")) if f.is_file()]
        (out / "payload.sha256").write_text("\n".join(manifest) + "\n", "utf-8")
        subprocess.run([iscc, "/Qp", "/O" + str(out), "/DPayload=" + str(stage),
                        str(HERE / "setup.iss")], check=True)
        exe = out / "Jarvis-Desktop-Setup-x64.exe"
        checksum = digest(exe) + "  " + exe.name
        (out / "SHA256SUMS.txt").write_text(checksum + "\n", "ascii")
        print(checksum)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    parser.add_argument("--offline", type=Path, help="Local directory with a Python ZIP and wheelhouse/")
    args = parser.parse_args()
    build(args.out.resolve(), args.offline.resolve() if args.offline else None)
