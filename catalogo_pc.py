"""Catalogo di Windows. Le scelte sono oggetti locali, mai percorsi del modello."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import time
from xml.etree import ElementTree
from urllib.parse import quote_plus, urlsplit

from desktop import application, canon

# Lettura fissa della cartella virtuale Applicazioni. Nessun input esterno e
# nessuna esecuzione dei file .lnk, dei loro argomenti o dei loro URL.
_INVENTARIO = r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$apps=(New-Object -ComObject Shell.Application).NameSpace('shell:AppsFolder')
$lista=foreach($a in $apps.Items()){
 try {
  $id=$a.ExtendedProperty('System.AppUserModel.ID')
  if ($id -like '*!*') {
   [pscustomobject]@{nome=$a.Name; pacchetto=$id; radice=$a.ExtendedProperty('System.AppUserModel.PackageInstallPath')}
  } else {
   $exe=$a.ExtendedProperty('System.Link.TargetParsingPath')
   if ($exe -like '*.exe') { [pscustomobject]@{nome=$a.Name; exe=$exe} }
  }
 } catch {}
}
ConvertTo-Json -InputObject @($lista) -Compress
"""
_ROOT = Path('C:/Windows')
_RADICI = (Path('C:/Program Files'), Path('C:/Program Files (x86)'), _ROOT/'System32')
_VIETATA = re.compile(
    r'(?:\b(?:cmd|pwsh|shell|wsl|linux|ubuntu|terminal\w*|git|bash|console|prompt|powershell\w*|'
    r'python\w*|perl|ruby|node|script|wscript|cscript|mshta|rundll32|explorer|macro|regedit|mmc|'
    r'codex|jarvis|plancia|installer|installa\w*|setup|remove|uninstall\w*|disinstall\w*|'
    r'admin\w*|amministr\w*|portafoglio|antivirus|sicurezza|gestione credenziali|'
    r'password\w*|msiexec|runas|shutdown|conhost|mstsc|anydesk|teamviewer|remote|'
    r'visual studio|code|blocco schermo|ripristino|backup|wallet|autenticazione|vpn|'
    r'firewall|taskmgr|defender|cmdkey)\b|windowsterminal|winpowershell|bitwarden|keepass|'
    r'1password|credential|desktop remoto|securityhealth|azure cli|prompt dei comandi|'
    r'powershell|msys|cygwin|autohotkey|vmware|virtualbox|regsvr32|script host)', re.I)
PACCHETTO = re.compile(r'[\w.-]+_[a-z0-9]{13}![\w.-]+', re.ASCII | re.I)
BROWSER = {'chrome.exe':'Chrome', 'msedge.exe':'Edge'}
_cache = (0., ())


def consentita(nome: str) -> bool:
    return bool(nome and not _VIETATA.search(nome.replace('_', ' ')))


@dataclass(frozen=True)
class App:
    nome: str
    # Per Win32 il programma è un .exe risolto, per i pacchetti un AUMID.
    identita: str
    tipo: str = 'exe'
    versione: tuple = ()
    immagine: str = ''

    @property
    def processo(self):
        return Path(self.identita).stem if self.tipo == 'exe' else self.immagine

    @property
    def browser(self):
        return BROWSER.get(Path(self.identita).name.casefold()) if self.tipo == 'exe' else None

    def corrisponde(self, w):
        if self.processo and w['app'].casefold() == self.processo.casefold():
            return True
        # Il titolo di una pagina può anche citare il nome di un'altra app.
        # Non equiparare finestre di eseguibili diversi sulla base del titolo.
        if self.processo and w['app'].casefold() not in ('applicationframehost','explorer'):
            return False
        titolo = ' ' + canon(w['title']) + ' '
        return any(' '+k+' ' in titolo for k in (
            canon(self.nome), canon(self.nome).removeprefix('microsoft ')) if len(k) >= 3)


def _classica(nome, percorso):
    raw = str(percorso or '')
    # Evita risoluzioni di UNC, drive utente e protocolli.
    if not re.match(r'^C:\\(?:Program Files(?: \(x86\))?|Windows\\System32)\\', raw, re.I):
        return None
    if not raw.lower().endswith('.exe') or not consentita(Path(raw).name):
        return None
    try:
        p = Path(raw).resolve(strict=True)
        if p.suffix.lower() != '.exe' or not p.is_file() or not consentita(p.name):
            return None
        if not any(p.is_relative_to(r) for r in _RADICI):
            return None
        st = p.stat()
        return App(nome, str(p), 'exe', (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns))
    except (OSError, ValueError, RuntimeError):
        return None


def _processo_pacchetto(radice, identita):
    """Nome reale anche quando il processo non si chiama come il programma."""
    try:
        f = Path(radice) / 'AppxManifest.xml'
        if f.stat().st_size > 2_000_000 or not f.resolve().is_relative_to(_RADICI[0]/'WindowsApps'):
            return ''
        appid = identita.split('!')[-1].casefold()
        for app in ElementTree.parse(f).findall('.//{*}Application'):
            if app.get('Id','').casefold() != appid:
                continue
            exe = Path(app.get('Executable',''))
            if exe.suffix.casefold()=='.exe':
                return exe.stem
    except (OSError,ValueError,RuntimeError,ElementTree.ParseError):
        pass
    return ''


def _app(row):
    nome = str(row.get('nome') or '').strip()
    if len(nome) > 85 or not consentita(nome) or re.search(r'[\x00-\x1f<>/\\]', nome):
        return None
    identita = str(row.get('pacchetto') or '')
    if identita and PACCHETTO.fullmatch(identita) and consentita(identita):
        root = str(row.get('radice') or '')
        if re.fullmatch(r'C:\\Program Files\\WindowsApps\\[^\\/:]+', root, re.I):
            image = _processo_pacchetto(root, identita)
            if not image or consentita(image):
                return App(nome, identita, 'appx', immagine=image)
        return None
    return _classica(nome, row.get('exe'))


def _inventario():
    apps = []
    try:
        report = subprocess.run(
            [str(_ROOT/'System32/WindowsPowerShell/v1.0/powershell.exe'),
             '-NoLogo', '-NoProfile', '-NonInteractive', '-Command', _INVENTARIO],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW, check=True)
        for row in json.loads(report.stdout.decode('utf-8-sig')):
            app = _app(row)
            if app:
                apps.append(app)
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        pass
    for name in ('Chrome', 'Edge', 'Word', 'Excel', 'PowerPoint', 'Blocco note', 'Calcolatrice'):
        if not any(canon(a.nome).removeprefix('microsoft ') == canon(name) for a in apps):
            try:
                app = _classica(name, application(name))
                if app:
                    apps.append(app)
            except (OSError, ValueError):
                pass
    # Le due superfici di configurazione di Windows non sono normali .lnk.
    apps.append(App('Impostazioni', 'ms-settings:', 'impostazioni', immagine='SystemSettings'))
    pannello = _classica('Pannello di controllo', _ROOT/'System32/control.exe')
    if pannello:
        apps.append(pannello)
    return tuple(sorted({a.identita.casefold(): a for a in apps}.values(),
                        key=lambda a: a.nome.casefold()))


async def applicazioni():
    global _cache
    if time.monotonic() >= _cache[0]:
        inventory = await asyncio.to_thread(_inventario)
        _cache = time.monotonic()+120, inventory
    return _cache[1]


def confermata(app):
    if app.tipo == 'exe':
        return _classica(app.nome, app.identita) == app
    if app.tipo == 'impostazioni':
        return app.identita == 'ms-settings:'
    return (app.tipo == 'appx' and PACCHETTO.fullmatch(app.identita)
            and consentita(app.identita) and app in _cache[1])


def avvia(app: App, url: str = ''):
    # Solo oggetti del catalogo. Non inoltrare alcun parametro generato.
    if not confermata(app):
        raise ValueError('app modificata')
    if url and (not app.browser or not url_web(url)):
        raise ValueError('navigazione non valida')
    if app.tipo == 'impostazioni':
        os.startfile('ms-settings:')
        return
    if app.tipo == 'appx':
        argv = [str(_ROOT/'explorer.exe'), 'shell:AppsFolder\\'+app.identita]
    else:
        argv = [app.identita] + ([url] if url else [])
    subprocess.Popen(argv, cwd=str(Path(argv[0]).parent), shell=False,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def url_web(url: str) -> bool:
    if (len(url) > 1400 or not url.startswith('https://')
            or re.search(r'[\x00-\x20\\<>"]|%0[ad]|%00', url, re.I)):
        return False
    try:
        v = urlsplit(url)
        host = v.hostname or ''
        if (v.username is not None or v.password is not None or v.port not in (443, None)
                or not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}', host)
                or host.endswith(('.local','.lan','.internal','.localhost','.ts.net','.home','.arpa'))):
            return False
        try:
            ipaddress.ip_address(host)
        except ValueError:
            return True
        return False
    except ValueError:
        return False


def destinazione(goal: str, estratto: str):
    """I dati di ricerca devono essere una citazione letterale della richiesta."""
    q = estratto.strip()
    if (not q or len(q)>260 or q.casefold() not in goal.casefold()
            or re.search(r'\d{7}|@|[\x00-\x1f]|\\|(?:password|credenziali|segreto|token|codice fiscale|chiave privata|carta di credito|pin|iban)\b',q,re.I)):
        return ''
    if q.startswith('https://'):
        if q not in re.findall(r'https://[^\s<>"]+',goal) or not url_web(q):
            return ''
        return q
    if '://' in q or not re.search(r'\b(?:cerc\w*|navig\w*|trova\w*|ricerc\w*|google|internet|chrome|edge|browser|web)\b',goal,re.I):
        return ''
    return 'https://www.google.com/search?q='+quote_plus(q)
