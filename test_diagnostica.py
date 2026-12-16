import asyncio
import os
import unittest
from unittest.mock import AsyncMock, patch

import diagnostica as d


class Misure(unittest.TestCase):
    def test_solo_valori_previsti(self):
        dati = d._normalizza(dict(cpu=0, ram=32*2**20, libera=8*2**20, difesa=False,
                                  avvio='2026-02-04T19:00', firme='2026-02-05',
                                  installazione='2026-02-06', account='non_esporre',
                                  volumi=[dict(unita='C:', totale=16*2**30, libero=2**30,
                                              etichetta='non_esporre')]))
        testo = d._testo(dati)
        self.assertNotIn('non_esporre', str(dati))
        self.assertEqual(dati['ram_pct'], 75)
        self.assertEqual(dati['volumi'][0]['percentuale_libera'], 6.2)
        self.assertIn('CPU al 0%', testo)
        self.assertIn('04/02/2026 alle 19:00', testo)
        self.assertIn('Defender disattivata', testo)
        self.assertIn('05/02/2026', testo)
        self.assertIn('06/02/2026', testo)

    def test_nessuna_deduzione_da_misure_invalide(self):
        dati = d._normalizza(dict(cpu=float('nan'), ram=8, libera=99,
                                  difesa='true', firme='2026-02-31', installazione='testo',
                                  volumi=[None, dict(unita='P:', totale=0, libero=0),
                                          dict(unita='non_esporre', totale=123, libero=0)]))
        self.assertEqual(dati, d._normalizza({}))
        self.assertIn('Non ho potuto leggere', d._testo(dati))
        self.assertNotIn('Defender attiva', d._testo(dati))

    def test_compatto_e_ordinato(self):
        elenco = [dict(unita=chr(i+65)+':', totale=100*2**30, libero=(26-i)*2**30)
                  for i in range(26)]
        testo = d._testo(d._normalizza(dict(volumi=elenco)))
        self.assertIn('Su Z restano 1 GiB', testo)
        self.assertNotIn('Su A restano', testo)
        self.assertIn('sei unità', testo)
        self.assertLessEqual(len(testo), 1200)


class ProcessoSimulato:
    def __init__(self):
        self.pronto = asyncio.Event()
        self.returncode = None
        self.stdout = self.righe()

    async def righe(self):
        yield b'json incompleto'
        yield b'{"cpu":6,"qualunque":"non_esporre"}'
        self.pronto.set()
        await asyncio.Future()

    def kill(self):
        self.returncode = -1

    async def wait(self):
        return self.returncode


@unittest.skipUnless(os.name == 'nt', 'Letture Windows')
class Errori(unittest.IsolatedAsyncioTestCase):
    async def test_timeout_parziale(self):
        proc = ProcessoSimulato()
        with patch.object(d.asyncio, 'create_subprocess_exec', AsyncMock(return_value=proc)) as avvia, \
             patch.object(d, '_TIMEOUT', 0.06):
            dati = await d.raccogli()
        self.assertEqual(avvia.await_args.args[-1], d._QUERY)
        self.assertTrue(dati['timeout'])
        self.assertEqual(dati['cpu_pct'], 6)
        self.assertNotIn('non_esporre', str(dati))
        self.assertEqual(proc.returncode, -1)

    async def test_stop_interrompe_il_sottoprocesso(self):
        proc = ProcessoSimulato()
        with patch.object(d.asyncio, 'create_subprocess_exec', AsyncMock(return_value=proc)):
            task = asyncio.create_task(d.raccogli())
            await asyncio.wait_for(proc.pronto.wait(), 1)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(proc.returncode, -1)

    async def test_accesso_non_disponibile(self):
        with patch.object(d.asyncio, 'create_subprocess_exec', AsyncMock(side_effect=PermissionError('non_esporre'))):
            testo = await d.riepilogo()
        self.assertIn('Non ho potuto leggere', testo)
        self.assertNotIn('non_esporre', testo)


if __name__ == '__main__':
    unittest.main()
