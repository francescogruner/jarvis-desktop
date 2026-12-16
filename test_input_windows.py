"""Prove offline del ponte Windows. La finestra sintetica richiede --smoke esplicito."""
import ctypes
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parent


def build(dest):
    fx = Path(os.environ["WINDIR"]) / r"Microsoft.NET\Framework64\v4.0.30319"
    libs = [fx / "WPF" / (name + ".dll") for name in
            ("UIAutomationClient", "UIAutomationTypes", "WindowsBase")]
    for name, refs in (("DesktopBridge", libs + ["System.Web.Extensions.dll", "System.Drawing.dll"]),
                       ("Laboratorio", ["System.Windows.Forms.dll", "System.Drawing.dll"])):
        sp.run([str(fx / "csc.exe"), "/nologo", "/target:exe", "/codepage:65001",
                *(f"/r:{ref}" for ref in refs), f"/out:{dest / name}.exe", ROOT / f"{name}.cs"],
               check=True, timeout=30, creationflags=sp.CREATE_NO_WINDOW)


def call(dest, pid, op, **args):
    if not isinstance(pid, int) or pid <= 0:
        raise ValueError("È obbligatorio il PID di laboratorio")
    line = json.dumps(dict(op=op, restrictPid=pid, **args)) + "\n"
    p = sp.run([dest / "DesktopBridge.exe"], input=line.encode(), capture_output=True,
               timeout=6, check=True, creationflags=sp.CREATE_NO_WINDOW)
    return json.loads(p.stdout)


class Offline(unittest.TestCase):
    def test_requires_pid(self):
        for pid in (None, 0, -1):
            with self.assertRaises(ValueError):
                call(None, pid, "drive")

    @unittest.skipUnless(os.name == "nt", "Solo Windows")
    def test_motion_and_input_layout_without_gestures(self):
        # Controlla la matematica su un desktop virtuale con origini negative.
        # Non viene invocata alcuna API di input.
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            build(root)
            verifier = root / "Verify.cs"
            verifier.write_text(r"""
using System;
using System.Reflection;
using System.Runtime.InteropServices;
class Verify {
 static int Main() {
  var bridge=Assembly.LoadFrom("DesktopBridge.exe").GetType("DesktopBridge");
  var input=bridge.GetNestedType("Input",BindingFlags.NonPublic);
  if(Marshal.SizeOf(input)!=(IntPtr.Size==8?40:28))return 1;
  var flags=BindingFlags.NonPublic|BindingFlags.Static;
  var absolute=bridge.GetMethod("Absolute",flags);
  foreach(int size in new[]{1080,1920,2560,3840,5760,7680}){
   const int origin=-2560;
   foreach(int x in new[]{origin,origin+1,origin+size/2,origin+size-1}){
    int normalized=(int)absolute.Invoke(null,new object[]{x,origin,size});
    if(normalized<0||normalized>65535||origin+normalized*size/65536!=x)return 2;
   }
  }
  var safe=bridge.GetMethod("SafeText",flags);
  foreach(var value in new[]{"","test\n","test\t","=A1","https://example.test","password","1234567","javascript:void(0)","cmd.exe"}){
   if((bool)safe.Invoke(null,new object[]{value}))return 3;
  }
  if(!(bool)safe.Invoke(null,new object[]{"Caffè e tè Ω prova"}))return 4;
  return 0;
 }
}
""", encoding="utf-8")
            compiler = Path(os.environ["WINDIR"]) / r"Microsoft.NET\Framework64\v4.0.30319\csc.exe"
            sp.run([compiler, "/nologo", "/codepage:65001", verifier], cwd=root,
                   check=True, timeout=30, creationflags=sp.CREATE_NO_WINDOW)
            sp.run([root / "Verify.exe"], cwd=root, check=True, timeout=5,
                   creationflags=sp.CREATE_NO_WINDOW)

    @unittest.skipUnless(os.name == "nt", "Solo Windows")
    def test_unknown_window(self):
        with tempfile.TemporaryDirectory() as d:
            build(Path(d))
            result = call(Path(d), 2147483647, "drive", id="inesistente", win="non-valida", since=1)
            self.assertEqual(result, {"ok": False})


def last_input():
    stamp = (ctypes.c_uint32 * 2)(8, 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(stamp)):
        raise OSError("GetLastInputInfo")
    return stamp[1]


def require(test, label):
    if not test:
        raise RuntimeError(label)


def smoke(dest):
    build(dest)
    since = last_input()
    time.sleep(2)
    require(last_input() == since, "PC in uso, prova non avviata")
    proc = sp.Popen([dest / "Laboratorio.exe", "--drive-lab"], stdout=sp.PIPE,
                    text=True, creationflags=sp.CREATE_NO_WINDOW)
    try:
        require(proc.stdout.readline().strip() == "OK", "Finestra non avviata")
        time.sleep(.2)

        def invoke(op, **args):
            require(proc.poll() is None, "Laboratorio chiuso")
            return call(dest, proc.pid, op, **args)

        windows = invoke("list")["windows"]
        require(len(windows) == 1 and windows[0]["title"] == f"Laboratorio Jarvis {proc.pid}"
                and windows[0]["app"] == "Laboratorio", "PID e titolo")
        win = windows[0]["key"]

        def scan():
            items = invoke("scan", win=win)["items"]
            require(not any(x["name"] in ("Invia", "Nascosto") for x in items), "Esclusioni UIA")
            return items

        def find(name, kind):
            choices = [x for x in scan() if x["kind"] == kind and x["name"] == name]
            require(len(choices) == 1, f"Controllo mancante o ambiguo {kind} {name}")
            return choices[0]["id"]

        def drive(item, text="", expected=True, **extra):
            nonlocal since
            require(last_input() == since, "Intervento esterno")
            request = dict(win=win, id=item, text=text, since=since)
            request.update(extra)
            result = invoke("drive", **request)
            if result == {"ok": False} and expected:
                current = invoke("list")["windows"]
                require(any(w["focus"] and w["key"] == win for w in current),
                        "Windows non ha concesso il primo piano al laboratorio")
            require(result == {"ok": expected}, f"Esito inatteso {result}")
            if expected:
                since = last_input()
            else:
                require(last_input() == since, "Input durante rifiuto")

        button = find("Verde", "premi")
        field = find("Argomento", "scrivi")
        drive(button, expected=False, x=1, y=1)
        drive(button, expected=False, since=None)
        drive(button, expected=False, since=since ^ 1)
        drive(button, "testo non richiesto", False)
        drive(field, "riga\nnuova", False)
        drive(field, "javascript:alert(1)", False)
        print("OK rifiuti prima dell'input", flush=True)
        drive(button)
        find("Blu", "premi")
        drive(button, expected=False)
        print("OK clic e rigetto del controllo precedente", flush=True)
        drive(field, "Caffè e tè Ω prova")
        require(field not in {x["id"] for x in scan()}, "Campo pieno ancora scrivibile")
        require("Caffè e tè Ω prova" not in invoke("read", win=win).get("text", ""),
                "Contenuto del campo esposto nella lettura")
        drive(field, "Secondo testo", False)
        print("OK tastiera Unicode e rigetto del campo pieno", flush=True)
        blue = find("Blu", "premi")
        require(last_input() == since, "Intervento esterno")
        require(invoke("hover", win=win, id=blue, since=since) == {"ok": True},
                "Indicazione senza clic non riuscita sul pulsante")
        since = last_input()
        require(find("Blu", "premi") == blue, "Pulsante variato")
        print("OK puntatore anticipato", flush=True)
        drive(find("Elenco", "giù"))
        drive(find("Elenco", "su"))
        print("OK rotellina", flush=True)
    finally:
        if proc.poll() is None:
            proc.terminate()
        events = proc.communicate(timeout=3)[0].splitlines()
    for event in ("down", "clic", "up", "testo", "wheel-down", "wheel-up"):
        require(events.count(event) == 1, f"Conteggio evento {event}: {events.count(event)}")
    require("forbidden" not in events and "key" in events, "Evento mancante o vietato")
    print("OK eventi reali ricevuti una volta sul solo PID del laboratorio")


if __name__ == "__main__":
    if sys.argv[1:] == ["--smoke"]:
        with tempfile.TemporaryDirectory() as d:
            smoke(Path(d))
    else:
        unittest.main()
