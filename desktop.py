"""Controlli Windows accessibili. Solo dopo l'abilitazione del desktop, con approvazione locale monouso."""
import asyncio as A,json,re,secrets,time,subprocess
from pathlib import Path
ROOT=Path(__file__).resolve().parent
def canon(text):
 return ' '.join(re.findall(r'\w+',text.casefold()))
def choose(lst,field,q):
 matches=[x for x in lst if canon(x[field])==canon(q)]
 if not matches and len(canon(q))>=3:matches=[x for x in lst if canon(q) in canon(x[field])]
 return matches[0] if len(matches)==1 else None
async def helper(operation,only=0,**params):
 # Nome distinto per far fallire senza clic anche un ponte precedente.
 if params.pop('independent',False) and operation in ('drive','visual'):
  operation+='_independent'
 proc=await A.create_subprocess_exec(str(ROOT/'DesktopBridge.exe'),stdin=-1,stdout=-1,stderr=-1,creationflags=subprocess.CREATE_NO_WINDOW)
 try:
  result,_=await A.wait_for(proc.communicate(json.dumps(dict(op=operation,restrictPid=only,**params),ensure_ascii=False).encode()+b'\n'),6)
  return json.loads(result)
 finally:
  if proc.returncode is None:
   try:proc.kill()
   except ProcessLookupError:pass
   await proc.wait()
APPLICATIONS={'word':'winword.exe','microsoft word':'winword.exe','excel':'excel.exe','powerpoint':'powerpnt.exe','power point':'powerpnt.exe','edge':'msedge.exe','microsoft edge':'msedge.exe','chrome':'chrome.exe','google chrome':'chrome.exe','calcolatrice':'calc.exe','blocco note':'notepad.exe'}
def application(name):
 import winreg
 exe=APPLICATIONS.get(canon(name))
 if not exe:return None
 root=Path('C:/Windows/System32')
 if exe in ('calc.exe','notepad.exe'):p=root/exe
 else:
  try:
   with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,'SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\'+exe) as k:
    p=Path(winreg.QueryValue(k,None).strip('"'))
  except OSError:return None
 p=p.resolve()
 if p.name.casefold()!=exe or not p.is_file():return None
 roots=(root,Path('C:/Program Files'),Path('C:/Program Files (x86)'))
 return p if any(p.is_relative_to(r.resolve()) for r in roots) else None
