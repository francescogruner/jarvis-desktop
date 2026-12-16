"""Prove locali del clic visivo. Nessuna iniezione di input, neanche con --snapshot."""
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


if __name__ == "__main__":
    if sys.argv[1:] == ["--snapshot"]:
        with tempfile.TemporaryDirectory() as folder:
            snapshot_test(Path(folder))
    else:
        unittest.main()
