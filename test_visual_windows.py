"""Prove locali del clic visivo. Solo --physical-canvas abilita input sul laboratorio."""
import base64
import json
import os
from pathlib import Path
import struct
import subprocess as sp
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parent


def compile_probe(dest):
    fx = Path(os.environ["WINDIR"]) / r"Microsoft.NET\Framework64\v4.0.30319"
    csc = [fx / "csc.exe", "/nologo", "/target:exe", "/codepage:65001", "/r:System.Drawing.dll"]
    refs = ["/r:System.Web.Extensions.dll"] + [
        f"/r:{fx / 'WPF' / lib}.dll" for lib in ("UIAutomationClient", "UIAutomationTypes", "WindowsBase")
    ]
    source = (ROOT / "DesktopBridge.cs").read_text(encoding="utf-8-sig")
    # Compila la sorgente reale, poi una copia separata priva di SendInput.
    sp.run([*csc, *refs, "/out:DesktopBridge.exe", ROOT / "DesktopBridge.cs"],
           cwd=dest, check=True, timeout=20, creationflags=sp.CREATE_NO_WINDOW)
    declaration = next(line for line in source.splitlines() if "extern uint SendInput(" in line)
    source = source.replace(declaration, """ static uint SendInput(uint count,Input[] inputs,int size){
        throw new InvalidOperationException("Input disabilitato durante la prova");
    }""")
    if "extern uint SendInput" in source:
        raise RuntimeError("Probe con input attivo")
    source = source[:source.index(" [MTAThread] static void Main()")] + r"""
 [MTAThread] static void Main() {
  try {
   SetProcessDpiAwarenessContext(new IntPtr(-4));
   var r=json.Deserialize<Req>(Console.ReadLine());
   if(r.op=="pixels"){
    using(var bmp=new System.Drawing.Bitmap(1500,900,System.Drawing.Imaging.PixelFormat.Format32bppRgb)){
     var client=new System.Drawing.Rectangle(-1100,10,1500,900);
     bool blank=false;
     try{Fingerprint(bmp,"win",client);}catch(InvalidOperationException){blank=true;}
     Require(blank);
     bmp.SetPixel(0,0,System.Drawing.Color.Blue);
     string hash=Fingerprint(bmp,"win",client);
     Require(hash==Fingerprint(bmp,"win",client)&&hash!=Fingerprint(bmp,"other",client));
     client.X++;
     Require(hash!=Fingerprint(bmp,"win",client));
     client.X--;
     bmp.SetPixel(1499,899,System.Drawing.Color.Green);
     Require(hash!=Fingerprint(bmp,"win",client));
     Console.WriteLine(json.Serialize(Preview(bmp,client,Fingerprint(bmp,"win",client))));
     return;
    }
   }
   Require(r.restrictPid>0);
   var w=Windows(r.restrictPid).Single(v=>v.key==r.win);
   Require(w.app=="Laboratorio"&&w.title=="Laboratorio visivo Jarvis "+r.restrictPid);
   if(r.op=="snapshot"){
    Console.WriteLine(json.Serialize(Visual(w,r)));
    return;
   }
   Require(r.op=="probe"&&r.x.HasValue&&r.y.HasValue);
   Canvas(w,r,new PhysicalPoint{x=r.x.Value,y=r.y.Value});
   Capture(w,r);
   Console.WriteLine(json.Serialize(new {ok=true}));
  }catch(Exception e){
   Console.Error.WriteLine(e);
   Console.WriteLine(json.Serialize(new {ok=false}));
  }
 }
}
"""
    probe = dest / "Probe.cs"
    probe.write_text(source, encoding="utf-8")
    sp.run([*csc, *refs, "/out:Probe.exe", probe], cwd=dest, check=True,
           timeout=20, creationflags=sp.CREATE_NO_WINDOW)
    sp.run([*csc, "/r:System.Windows.Forms.dll", "/out:Laboratorio.exe", ROOT / "Laboratorio.cs"],
           cwd=dest, check=True, timeout=20, creationflags=sp.CREATE_NO_WINDOW)


def call(dest, pid, op, **args):
    if op not in ("list", "scan", "snapshot", "pixels", "probe"):
        raise ValueError("Solo test senza input")
    if op != "pixels" and pid <= 0:
        raise ValueError("PID mancante")
    program = "DesktopBridge.exe" if op in ("list", "scan") else "Probe.exe"
    line = json.dumps(dict(op=op, restrictPid=pid, **args)) + "\n"
    child = sp.run([dest / program], input=line.encode(), capture_output=True,
                   check=True, timeout=6, creationflags=sp.CREATE_NO_WINDOW)
    result = json.loads(child.stdout)
    if op != "probe" and result.get("ok") is False:
        raise RuntimeError(child.stderr.decode("utf-8", "replace")[:800])
    return result


def check_png(frame):
    data = base64.b64decode(frame["image"], validate=True)
    if len(data) > 960 * 1024 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise RuntimeError("PNG non valido")
    width, height = struct.unpack(">II", data[16:24])
    if (width, height) != (frame["width"], frame["height"]) or width > 1280 or height > 800:
        raise RuntimeError("Geometria PNG non valida")
    if len(frame["fingerprint"]) != 64:
        raise RuntimeError("Impronta non valida")


class VisualOffline(unittest.TestCase):
    def test_no_physical_input(self):
        for op in ("visual", "act", "drive", "hover", "focus"):
            with self.assertRaises(ValueError):
                call(None, 1, op)

    @unittest.skipUnless(os.name == "nt", "Solo Windows")
    def test_fingerprint_and_limits(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            compile_probe(root)
            frame = call(root, 0, "pixels")
            check_png(frame)
            self.assertEqual(frame["left"], -1100)
            self.assertEqual((frame["clientWidth"], frame["clientHeight"]), (1500, 900))


def snapshot_test(dest):
    compile_probe(dest)
    proc = sp.Popen([dest / "Laboratorio.exe", "--visual-lab"], stdout=sp.PIPE,
                    text=True, creationflags=sp.CREATE_NO_WINDOW)
    try:
        if proc.stdout.readline().strip() != "OK":
            raise RuntimeError("Laboratorio non avviato")
        for _ in range(24):
            windows = call(dest, proc.pid, "list")["windows"]
            if len(windows) == 1 and windows[0]["focus"]:
                break
            time.sleep(.25)
        else:
            raise RuntimeError("Il laboratorio richiede il primo piano")
        win = windows[0]["key"]
        frame = call(dest, proc.pid, "snapshot", win=win)
        check_png(frame)
        print(f"PNG del solo laboratorio {frame['width']}×{frame['height']}", flush=True)
        args = dict(win=win, fingerprint=frame["fingerprint"], x=frame["left"]+frame["clientWidth"]//2,
                    y=frame["top"]+frame["clientHeight"]//2)

        def probe(expected, **changes):
            result = call(dest, proc.pid, "probe", **(args | changes))
            if result != {"ok": expected}:
                raise RuntimeError(f"Verifica del solo punto fallita, atteso {expected}")

        probe(True)
        probe(False, fingerprint="0"*64)
        probe(False, x=frame["left"]-1)
        controls = call(dest, proc.pid, "scan", win=win)["items"]
        button = next(c for c in controls if c["name"] == "Attiva" and c["kind"] == "premi")
        probe(False, x=button["x"], y=button["y"])
        print("Canvas valido. Rifiutati pulsante, punto esterno e impronta diversa.")
    finally:
        if proc.poll() is None:
            proc.terminate()
        events = proc.communicate(timeout=3)[0].splitlines()
        if "canvas" in events:
            raise RuntimeError("Il disegno è cambiato durante la prova")


def require_lab(ok, reason):
    if not ok:
        raise RuntimeError(reason)


async def physical_canvas(dest):
    """Solo --physical-canvas. PID figlio, nessun servizio, solo disegno di prova."""
    import asyncio
    import ctypes
    from ctypes import wintypes
    import io
    from unittest.mock import patch
    from PIL import Image
    import agente_pc
    import clic_visivo
    import desktop
    from sessione_visiva import Piano, Occhi

    compile_probe(dest)
    user = ctypes.windll.user32
    user.WindowFromPoint.argtypes = [wintypes.POINT]
    user.WindowFromPoint.restype = wintypes.HWND
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]

    def tick():
        return agente_pc._ultimo_input()

    # Attesa passiva. Se il PC resta in uso il test non apre neppure la finestra.
    for _ in range(24):
        since = tick()
        if ((ctypes.windll.kernel32.GetTickCount()-since)&4294967295) >= 10000:
            break
        await asyncio.sleep(.5)
    else:
        raise RuntimeError("PC in uso, nessun input inviato")

    proc = sp.Popen([dest / "Laboratorio.exe", "--visual-pointer"], stdout=sp.PIPE,
                    text=True, creationflags=sp.CREATE_NO_WINDOW)
    try:
        require_lab(proc.stdout.readline().strip() == "OK", "Laboratorio non avviato")
        await asyncio.sleep(.35)
        pid = proc.pid

        def quiet():
            require_lab(proc.poll() is None and tick() == since, "Intervento esterno o laboratorio chiuso")
            point = wintypes.POINT()
            owner = wintypes.DWORD()
            require_lab(user.GetCursorPos(ctypes.byref(point)), "Puntatore non disponibile")
            hwnd = user.WindowFromPoint(point)
            user.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            require_lab(owner.value == pid, "Il puntatore è fuori dal laboratorio")

        async def target():
            windows = (await desktop.helper("list", pid))["windows"]
            require_lab(len(windows) == 1 and windows[0]["title"] == f"Laboratorio visivo Jarvis {pid}"
                        and windows[0]["app"] == "Laboratorio", "PID e titolo")
            return windows[0]

        quiet()
        w = await target()
        key = w["key"]
        if not w["focus"]:
            items = (await desktop.helper("scan", pid, win=key))["items"]
            choices = [item for item in items if item["name"] == "Attiva" and item["kind"] == "premi"]
            require_lab(len(choices)==1, "Attivazione non univoca")
            quiet()
            result = await desktop.helper("drive", pid, win=key, id=choices[0]["id"], text="", since=since)
            require_lab(result.get("ok"), "Attivazione del solo laboratorio rifiutata")
            since = tick()
            await asyncio.sleep(.35)
        quiet()
        w = await target()
        require_lab(w["focus"] and w["key"] == key, "Primo piano del laboratorio richiesto")

        # Il pianificatore di prova opera su un solo disegno noto e non usa modelli esterni.
        class SyntheticModel:
            step = 0

            async def call(self, kind, prompt, limit, structured):
                self.step += 1
                require_lab(self.step <= 2 and "Laboratorio" in prompt, "Piano estraneo alla prova")
                if self.step == 1:
                    return '{"azione":"osserva","indice":0}'
                return '{"azione":"indica","testo":"Rettangolo centrale"}'

            async def visual(self, prompt, limit, jpg):
                with Image.open(io.BytesIO(jpg)) as im:
                    require_lab(im.size == (520,300), "Dimensioni inattese")
                    red, green, blue = im.convert("RGB").split()
                    from PIL import ImageChops
                    mask = ImageChops.subtract(green,red).point(lambda v: 255 if v>60 else 0)
                    x1,y1,x2,y2 = mask.getbbox()
                    require_lab(abs(x1-120)<=3 and abs(x2-400)<=3 and abs(y1-72)<=3 and abs(y2-228)<=3,
                                "Bersaglio sintetico non riconosciuto")
                    return json.dumps(dict(x=round((x1+x2)*500/im.width), y=round((y1+y2)*500/im.height),
                                           nome="rettangolo verde"))

        approvals = []
        steps = []
        outputs = []
        before = None

        def cursor():
            p=wintypes.POINT()
            require_lab(user.GetCursorPos(ctypes.byref(p)), "Posizione non disponibile")
            return p.x,p.y
        home=cursor()
        async def bridge(op, only, **params):
            nonlocal since, before
            quiet()
            require_lab(only == pid and op in {"list","scan","read","snapshot","visual"},
                        "Operazione esterna al laboratorio")
            if op!="list":
                require_lab(params["win"] == key, "Finestra diversa")
            if op=="visual":
                require_lab(before and steps.count("visual")==0 and len(approvals)==3 and approvals[-1],
                            "Clic non approvato o ripetuto")
                require_lab(params["fingerprint"] == before["fingerprint"] and params["since"] == since and
                            abs(params["x"]-before["left"]-260)<=2 and abs(params["y"]-before["top"]-150)<=2,
                            "Solo il centro del disegno è consentito")
            steps.append(op)
            result=await desktop.helper(op,only,**params)
            if op=="visual":
                require_lab(result.get("ok"), "Clic annullato " + str(result.get("reason","")))
                require_lab(params.get("independent") and cursor()==home, "Cursore non ripristinato")
                since=tick()
            if op=="snapshot":
                check_png(result)
                if before is None:
                    before=result
                else:
                    require_lab(result["fingerprint"]!=before["fingerprint"], "Canvas invariato")
                    image=clic_visivo.apri(result)
                    r,g,b=image.getpixel((140,100))
                    require_lab(b>g and b>r, "Manca il rettangolo blu")
            return result

        async def emit(kind, msg, **options):
            if kind=="propostaPC":
                quiet()
                approvals.append(bool(options.get("preview")))
                require_lab(len(approvals)<=3 and agent.approve(options["token"]), "Proposta inattesa")
                require_lab(not agent.approve(options["token"]), "Token riutilizzabile")
            if kind in {"finePC","errorePC"}:
                outputs.append((kind,msg))

        agent = agente_pc.Agente(Piano(SyntheticModel(),Occhi()),emit,only=pid)
        agent.drive=True
        agent.indipendente=True
        with patch.object(agente_pc,"helper",bridge),patch.object(clic_visivo,"helper",bridge):
            await asyncio.wait_for(agent.start("Clicca il rettangolo verde nel Laboratorio"),20)
        require_lab(len(outputs)==1 and outputs[0][0]=="finePC", str(outputs))
        require_lab(steps.count("visual")==1 and steps.count("snapshot")==2 and approvals==[False,False,True],
                    "Sequenza inattesa")
    finally:
        if proc.poll() is None:
            proc.terminate()
        events=proc.communicate(timeout=3)[0].splitlines()
    require_lab(events.count("canvas")==1 and events.count("active")<=1, "Numero di clic inatteso")
    print("OK agente, tre conferme sintetiche, un clic fisico su canvas, cursore ripristinato e rettangolo blu verificato")


def physical_test():
    import asyncio
    from unittest.mock import patch
    import desktop
    with tempfile.TemporaryDirectory() as d:
        with patch.object(desktop,"ROOT",Path(d)):
            asyncio.run(physical_canvas(Path(d)))


if __name__ == "__main__":
    if sys.argv[1:] == ["--physical-canvas"]:
        physical_test()
    elif sys.argv[1:] == ["--snapshot"]:
        with tempfile.TemporaryDirectory() as folder:
            snapshot_test(Path(folder))
    else:
        unittest.main()
