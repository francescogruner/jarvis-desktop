"""Indicatore locale facoltativo. Non genera eventi di mouse o tastiera."""
import asyncio
import subprocess
from pathlib import Path

from desktop import helper


class Puntatore:
    def __init__(self, only=0):
        self.only = only
        self.proc = None
        self.rev = 0
        self.lock = asyncio.Lock()

    def hide(self):
        self.rev += 1
        proc, self.proc = self.proc, None
        if proc and proc.returncode is None:
            try:
                proc.stdin.close()
                proc.terminate()
            except (OSError, ProcessLookupError, RuntimeError):
                pass

    async def preview(self, window_key, item):
        """True indica un bersaglio mostrato, False indica annullamento."""
        rev = self.rev
        x,y = item.get('x'),item.get('y')
        if type(x) is not int or type(y) is not int:
            return False
        async with self.lock:
            if rev != self.rev:
                return False
            try:
                check = await helper('point', self.only, win=window_key, x=x, y=y)
                if rev != self.rev:
                    return False
                if not check.get('ok') or not check.get('hwnd'):
                    return False
                # Il centro di un'area scorrevole può essere occupato da un figlio.
                if (item.get('kind') not in ('su','giù') and check.get('id')
                        and item.get('id') != check['id']):
                    return False
                if not self.proc or self.proc.returncode is not None:
                    proc = await asyncio.create_subprocess_exec(
                        str(Path(__file__).with_name('IndicatorePC.exe')),
                        stdin=-1,stdout=-1,stderr=subprocess.DEVNULL,
                        creationflags=subprocess.CREATE_NO_WINDOW)
                    if rev != self.rev:
                        if proc.returncode is None:
                            proc.terminate()
                        return False
                    self.proc = proc
                proc = self.proc
                proc.stdin.write(f"{x} {y} {int(check['hwnd'])}\n".encode('ascii'))
                await proc.stdin.drain()
                row = await asyncio.wait_for(proc.stdout.readline(), 3)
                return rev == self.rev and row.strip()==b'shown'
            except asyncio.CancelledError:
                self.hide()
                raise
            except (OSError, ValueError, RuntimeError, asyncio.TimeoutError):
                self.hide()
                return False
