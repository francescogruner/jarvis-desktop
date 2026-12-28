"""Letture locali di Windows, senza query del modello o testo proveniente dall'utente."""
import asyncio
import json
import math
import os
import re
import subprocess
from datetime import datetime
from pathlib import Path

_TIMEOUT = 4.5
# Una riga JSON per sezione. Se un provider non risponde, conserviamo le misure già ricevute.
# I valori restituiti sono solo numeri, date e lettere di unità locali.
_QUERY = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
function Misura-Jarvis([hashtable]$dati) {
    [Console]::WriteLine((ConvertTo-Json -InputObject $dati -Depth 3 -Compress))
    [Console]::Out.Flush()
}
try {
    $s = Get-CimInstance -ClassName Win32_OperatingSystem -Property TotalVisibleMemorySize,FreePhysicalMemory,LastBootUpTime
    Misura-Jarvis @{ram=$s.TotalVisibleMemorySize; libera=$s.FreePhysicalMemory; avvio=$s.LastBootUpTime.ToString('yyyy-MM-ddTHH:mm')}
} catch {}
try {
    $volumi = @(Get-CimInstance -ClassName Win32_LogicalDisk -Filter 'DriveType = 3' -Property DeviceID,Size,FreeSpace |
        ForEach-Object { @{unita=$_.DeviceID; totale=$_.Size; libero=$_.FreeSpace} })
    Misura-Jarvis @{volumi=$volumi}
} catch {}
try {
    $d = Get-CimInstance -Namespace 'root/Microsoft/Windows/Defender' -ClassName MSFT_MpComputerStatus -Property RealTimeProtectionEnabled,AntivirusSignatureLastUpdated
    Misura-Jarvis @{difesa=$d.RealTimeProtectionEnabled}
    if ($d.AntivirusSignatureLastUpdated) { Misura-Jarvis @{firme=$d.AntivirusSignatureLastUpdated.ToString('yyyy-MM-dd')} }
} catch {}
try {
    $e = Get-WinEvent -FilterHashtable @{LogName='System'; ProviderName='Microsoft-Windows-WindowsUpdateClient'; Id=19} -MaxEvents 1
    Misura-Jarvis @{installazione=$e.TimeCreated.ToString('yyyy-MM-dd')}
} catch {}
try {
    $cpu = Get-CimInstance -ClassName Win32_Processor -Property LoadPercentage |
        Where-Object { $null -ne $_.LoadPercentage } | Measure-Object -Property LoadPercentage -Average
    Misura-Jarvis @{cpu=$cpu.Average}
} catch {}
"""


def _numero(v, limite):
    return type(v) in (int, float) and 0 <= v <= limite and math.isfinite(v)


def _data(v, con_ora=False):
    if not isinstance(v, str):
        return None
    formato = '%Y-%m-%dT%H:%M' if con_ora else '%Y-%m-%d'
    try:
        return datetime.strptime(v, formato).strftime(formato)
    except ValueError:
        return None


def _normalizza(raw, timeout=False):
    """Nessun campo di testo libero passa al modulo vocale."""
    cpu, ram, libera = (raw.get(k) for k in ('cpu', 'ram', 'libera'))
    dati = {
        'cpu_pct': round(cpu, 1) if _numero(cpu, 100) else None,
        'ram_pct': None, 'ram_totale_gib': None, 'ram_disponibile_gib': None,
        'volumi': [],
        'avvio': _data(raw.get('avvio'), True),
        'defender_tempo_reale': raw.get('difesa') if type(raw.get('difesa')) is bool else None,
        'definizioni': _data(raw.get('firme')),
        'ultimo_aggiornamento_registrato': _data(raw.get('installazione')),
        'timeout': timeout,
    }
    if _numero(ram, 2**50) and ram and _numero(libera, ram):
        dati.update(ram_pct=round(100*(ram-libera)/ram, 1),
                    ram_totale_gib=round(ram/2**20, 1), ram_disponibile_gib=round(libera/2**20, 1))
    voci = raw.get('volumi')
    for v in voci[:26] if isinstance(voci, list) else ():
        if not isinstance(v, dict) or not re.fullmatch('[A-Z]:', str(v.get('unita'))):
            continue
        totale, libero = v.get('totale'), v.get('libero')
        if _numero(totale, 2**64) and totale and _numero(libero, totale):
            dati['volumi'].append(dict(unita=v['unita'], gib_totali=round(totale/2**30, 1),
                                       gib_liberi=round(libero/2**30, 1),
                                       percentuale_libera=round(100*libero/totale, 1)))
    return dati


async def raccogli() -> dict:
    """Stato puntuale del PC. Un valore None indica una misura non disponibile."""
    if os.name != 'nt':
        return _normalizza({})
    exe = Path(os.environ.get('SystemRoot', r'C:\Windows'))/'System32/WindowsPowerShell/v1.0/powershell.exe'
    proc, raw, scaduto = None, {}, False
    try:
        async with asyncio.timeout(_TIMEOUT):
            proc = await asyncio.create_subprocess_exec(
                str(exe), '-NoProfile', '-NoLogo', '-NonInteractive', '-Command', _QUERY,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW, limit=16384)
            async for riga in proc.stdout:
                try:
                    dato = json.loads(riga)
                except (ValueError, RecursionError):
                    continue
                if isinstance(dato, dict):
                    raw.update(dato)
            await proc.wait()
    except TimeoutError:
        scaduto = True
    except (OSError, ValueError, NotImplementedError):
        pass
    finally:
        if proc is not None and proc.returncode is None:
            try:
                proc.kill()
                await asyncio.wait_for(proc.wait(), .75)
            except (OSError, TimeoutError):
                pass
    return _normalizza(raw, scaduto)


def _formato(n):
    return f'{n:g}'.replace('.', ',')


def _giorno(iso):
    return '/'.join(reversed(iso[:10].split('-')))


def _testo(dati):
    frasi = []
    mancanti = []
    if dati['cpu_pct'] is not None:
        frasi.append(f"CPU al {_formato(dati['cpu_pct'])}% al momento della lettura.")
    else:
        mancanti.append('CPU')
    if dati['ram_pct'] is not None:
        frasi.append(f"RAM in uso al {_formato(dati['ram_pct'])}%, con {_formato(dati['ram_disponibile_gib'])} GiB disponibili su {_formato(dati['ram_totale_gib'])}.")
    else:
        mancanti.append('RAM')
    volumi = sorted(dati['volumi'], key=lambda x: x['percentuale_libera'])
    for v in volumi[:6]:
        frasi.append(f"Su {v['unita'][0]} restano {_formato(v['gib_liberi'])} GiB liberi su {_formato(v['gib_totali'])}.")
    if len(volumi) > 6:
        frasi.append('Ho indicato le sei unità con la percentuale di spazio libero più bassa.')
    if not volumi:
        mancanti.append('spazio sui dischi locali')
    if dati['avvio']:
        frasi.append(f"Ultimo avvio il {_giorno(dati['avvio'])} alle {dati['avvio'][11:]}.")
    else:
        mancanti.append('ultimo avvio')
    if dati['defender_tempo_reale'] is not None:
        stato = 'attiva' if dati['defender_tempo_reale'] else 'disattivata'
        frasi.append(f'Protezione in tempo reale di Defender {stato}.')
    else:
        mancanti.append('protezione di Defender')
    if dati['definizioni']:
        frasi.append(f"Firme di Defender del {_giorno(dati['definizioni'])}.")
    else:
        mancanti.append('firme di Defender')
    if dati['ultimo_aggiornamento_registrato']:
        frasi.append(f"Ultima installazione registrata da Windows Update il {_giorno(dati['ultimo_aggiornamento_registrato'])}.")
    else:
        mancanti.append('ultimo aggiornamento registrato')
    if mancanti:
        frasi.append('Non ho potuto leggere ' + ', '.join(mancanti) + '.')
    if dati['timeout']:
        frasi.append('Il tempo per il controllo è scaduto.')
    return '\n'.join(frasi)[:1200]


async def riepilogo() -> str:
    """Sintesi italiana per voce e schermo. Non esegue scansioni o riparazioni."""
    return _testo(await raccogli())


def summary_en(data):
    """Format only fields validated by _normalizza, without a model call."""
    lines = []
    missing = []
    if data['cpu_pct'] is not None:
        lines.append(f"CPU usage {data['cpu_pct']:g}%.")
    else:
        missing.append("CPU")
    if data['ram_pct'] is not None:
        lines.append(f"Memory usage {data['ram_pct']:g}%, {data['ram_disponibile_gib']:g} GiB available of {data['ram_totale_gib']:g}.")
    else:
        missing.append("memory")
    for v in sorted(data['volumi'], key=lambda x: x['percentuale_libera'])[:6]:
        lines.append(f"Drive {v['unita'][0]} has {v['gib_liberi']:g} GiB free of {v['gib_totali']:g}.")
    if not data['volumi']:
        missing.append("storage")
    if len(data['volumi']) > 6:
        lines.append("Showing the six drives with the lowest percentage of free space.")
    for key, label in [('avvio', 'Last boot'), ('definizioni', 'Defender signatures'),
                       ('ultimo_aggiornamento_registrato', 'Last recorded Windows update')]:
        if data[key]:
            lines.append(f"{label} · {data[key].replace('T', ' ')}")
        else:
            missing.append(label.lower())
    if data['defender_tempo_reale'] is not None:
        lines.append("Defender real-time protection is " + ("on." if data['defender_tempo_reale'] else "off."))
    else:
        missing.append("Defender protection")
    if missing:
        lines.append("Unavailable · " + ", ".join(missing) + ".")
    if data['timeout']:
        lines.append("The check timed out.")
    return '\n'.join(lines)[:1200]
