// UI Automation in un processo a tempo limitato. Il processo non riceve script o percorsi.
using System;
using System.Diagnostics;
using System.Collections.Generic;
using System.Linq;
using System.Windows.Automation;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using System.Security.Cryptography;

class DesktopBridge {
 [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr hwnd);
 [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
 [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr hwnd);
 [DllImport("user32.dll")] static extern bool IsIconic(IntPtr hwnd);
 [DllImport("user32.dll")] static extern bool ShowWindowAsync(IntPtr hwnd,int cmd);
 [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
 [DllImport("user32.dll",CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr hwnd,StringBuilder b,int len);
 [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr hwnd,out uint pid);
 [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc fn,IntPtr l);
 [DllImport("dwmapi.dll")] static extern int DwmGetWindowAttribute(IntPtr hwnd,int key,out int v,int len);
 delegate bool EnumProc(IntPtr h,IntPtr arg);
 static JavaScriptSerializer json=new JavaScriptSerializer();
 static Regex blocked=new Regex(@"password|passkey|keepass|bitwarden|1password|portafoglio|wallet|powershell|terminale|prompt dei comandi|gestione credenziali|sicurezza di windows|area riservata|autenticazione|banking|accesso a windows|gestione attività|controllo dell.account|jarvis · studio pc|plancia · jarvis sul pc|^plancia( \(prova\))?$",RegexOptions.IgnoreCase);
 static Regex sensitive=new Regex(@"password|passcode|segreto|carta di credito|fatturazione|metodo di pagamento|codice di sicurezza|\b(pin|otp|cvc|cvv|iban|paga|buy|pay|send|invia|acquista|consenti|elimina|delete|remove|rimuovi|pubblica|publish|spegni|riavvia|formatta|conferma|sign in|accedi|login|autorizza|installa|scarica|esegui)\b",RegexOptions.IgnoreCase);
 static string Id(string x){using(var sha=SHA256.Create())return BitConverter.ToString(sha.ComputeHash(Encoding.UTF8.GetBytes(x))).Replace("-","");}
 static string Clean(string x){return Regex.Replace(x??"",@"[\p{C}\s]+"," ").Trim();}
 static string Title(IntPtr h){var b=new StringBuilder(500);GetWindowText(h,b,b.Capacity);return Clean(b.ToString());}
 public class Req {public string op{get;set;}public string win{get;set;} public string id{get;set;}public string text{get;set;}public int restrictPid{get;set;}public int? x{get;set;}public int? y{get;set;}public uint? since{get;set;}}
 class Window {public IntPtr h;public uint pid;public string title,app,key,instance;}
 static Window Inspect(IntPtr h,int only) {
  uint pid;GetWindowThreadProcessId(h,out pid);
  if(pid==0||(only!=0&&pid!=only)||!IsWindowVisible(h))return null;
  int hide;if(DwmGetWindowAttribute(h,14,out hide,4)==0&&hide!=0)return null;
  var title=Title(h);if(title.Length==0||blocked.IsMatch(title)||title=="Program Manager")return null;
  using(var p=Process.GetProcessById((int)pid)){
   var app=p.ProcessName;
   if(Regex.IsMatch(app,@"^(cmd|pwsh|powershell(_ise)?|conhost|windowsterminal|regedit|mmc|mstsc|taskmgr|credentialuibroker|securityhealthsystray|code|codex|wsl|consent|runas|devenv|osascript|anydesk|teamviewer)$",RegexOptions.IgnoreCase)||blocked.IsMatch(app))return null;
   return new Window{h=h,pid=pid,title=title,app=app,instance=Id(h+"|"+pid+"|"+p.StartTime.ToUniversalTime().Ticks),key=Id(h+"|"+pid+"|"+p.StartTime.ToUniversalTime().Ticks+"|"+title)};
  }
 }
 static List<Window> Windows(int pid){
  var all=new List<Window>();
  EnumWindows(delegate(IntPtr h,IntPtr _){try{var window=Inspect(h,pid);if(window!=null)all.Add(window);}catch{}return all.Count<100;},IntPtr.Zero);
  return all;
 }
 class Item { public string id,name,kind; public object pattern; public AutomationElement el; }
 static List<Item> Controls(Window w){
  var root=AutomationElement.FromHandle(w.h);
  var list=new List<Item>();
  var types=new[]{ControlType.Button,ControlType.RadioButton,ControlType.TabItem,ControlType.ListItem,ControlType.DataItem,ControlType.Hyperlink,ControlType.Edit,ControlType.MenuItem,ControlType.CheckBox,ControlType.TreeItem,ControlType.ComboBox};
  var cond=new OrCondition(types.Select(t=>(Condition)new PropertyCondition(AutomationElement.ControlTypeProperty,t)).ToArray());
  var scroll=new PropertyCondition(AutomationElement.IsScrollPatternAvailableProperty,true);
  var filter=new AndCondition(new OrCondition(cond,scroll),new PropertyCondition(AutomationElement.IsOffscreenProperty,false),new PropertyCondition(AutomationElement.IsEnabledProperty,true),new PropertyCondition(AutomationElement.IsPasswordProperty,false));
  foreach(AutomationElement e in root.FindAll(TreeScope.Descendants,filter)){
   if(list.Count>=220)break;
   try{
    var c=e.Current;
    if(c.ProcessId!=w.pid||c.IsPassword||c.IsOffscreen||!c.IsEnabled||c.BoundingRectangle.IsEmpty)continue;
    var name=Clean(c.Name);
    if(name.Length>540||sensitive.IsMatch(name)||sensitive.IsMatch(c.AutomationId)||blocked.IsMatch(name)||Regex.IsMatch(name,@"(?i)\b(?:sk-[\w-]{12,}|[0-9]{6,}|[\w-]{40,})\b"))continue;
    object obj;
    var key=w.key+"|"+String.Join(".",e.GetRuntimeId())+"|"+c.AutomationId+"|"+c.ControlType.Id+"|"+name+"|"+c.BoundingRectangle;
    if(e.TryGetCurrentPattern(ScrollPattern.Pattern,out obj)&&((ScrollPattern)obj).Current.VerticallyScrollable){
     foreach(var dir in new[]{"su","giù"})list.Add(new Item{kind=dir,id=Id(key+dir),name=(name==""?"Pagina":name),pattern=obj,el=e});
    }
    if(name.Length>180)name=name.Substring(0,177)+"...";
    if(name=="")continue;
    string kind;
    if(c.ControlType==ControlType.Edit){
     if(!e.TryGetCurrentPattern(ValuePattern.Pattern,out obj))continue;
     var info=((ValuePattern)obj).Current;
     if(info.IsReadOnly||info.Value!="")continue;
     kind="scrivi";
    }else if(e.TryGetCurrentPattern(SelectionItemPattern.Pattern,out obj))kind="seleziona";
    else if(c.ControlType==ControlType.CheckBox&&e.TryGetCurrentPattern(TogglePattern.Pattern,out obj)){kind="commuta";key+="|"+((TogglePattern)obj).Current.ToggleState;}
    else if(e.TryGetCurrentPattern(InvokePattern.Pattern,out obj))kind="premi";
    else if(e.TryGetCurrentPattern(ExpandCollapsePattern.Pattern,out obj))kind="espandi";
    else continue;
    list.Add(new Item{id=Id(key+kind),name=name,kind=kind,pattern=obj,el=e});
   }catch{}
  }
  return list;
 }
 static object VisibleText(Window w,Req req){
  var root=AutomationElement.FromHandle(w.h);
  if(IsIconic(w.h))return new{ok=false,text=""};
  var output=new StringBuilder();var seen=new HashSet<string>();
  var types=new[]{ControlType.Text,ControlType.Document,ControlType.ListItem,ControlType.DataItem,ControlType.HeaderItem};
  var select=new OrCondition(types.Select(t=>(Condition)new PropertyCondition(AutomationElement.ControlTypeProperty,t)).ToArray());
  var filter=new AndCondition(select,new PropertyCondition(AutomationElement.IsOffscreenProperty,false),
      new PropertyCondition(AutomationElement.IsPasswordProperty,false));
  foreach(AutomationElement e in root.FindAll(TreeScope.Descendants,filter)){
   if(output.Length>=4600)break;
   try{
    var c=e.Current;
    if(c.ProcessId!=w.pid||c.IsOffscreen||c.IsPassword||c.BoundingRectangle.IsEmpty||sensitive.IsMatch(c.AutomationId))continue;
    var str=Clean(c.Name);
    if(c.ControlType==ControlType.Document)continue; // solo nodi visibili, nessun accesso al contenuto completo
    if(str.Length==0||str.Length>2200||sensitive.IsMatch(str)||blocked.IsMatch(str)||Regex.IsMatch(str,@"(?i)\b(?:sk-[\w-]{12,}|[0-9]{6,}|[\w-]{40,})\b"))continue;
    if(seen.Add(str))output.AppendLine(str);
   }catch{}
  }
  if(Inspect(w.h,req.restrictPid).key!=req.win)throw new Exception();
  var text=output.ToString().Trim();return new{ok=true,text=text.Substring(0,Math.Min(text.Length,4800))};
 }
 [StructLayout(LayoutKind.Sequential)] struct PhysicalPoint { public int x,y; }
 [StructLayout(LayoutKind.Sequential)] struct Rect { public int left,top,right,bottom; }
 [StructLayout(LayoutKind.Sequential)] struct LastInput { public uint cbSize, tick; }
 [DllImport("user32.dll")] static extern IntPtr WindowFromPoint(PhysicalPoint pt);
 [DllImport("user32.dll")] static extern IntPtr GetAncestor(IntPtr h,int flags);
 [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr h,out Rect r);
 [DllImport("user32.dll")] static extern bool GetLastInputInfo(ref LastInput input);
 [DllImport("user32.dll")] static extern bool SetProcessDpiAwarenessContext(IntPtr context);
 static void CheckInput(Req req){
  if(!req.since.HasValue)return;
  var current=new LastInput{cbSize=(uint)Marshal.SizeOf(typeof(LastInput))};
  if(!GetLastInputInfo(ref current)||current.tick!=req.since.Value)throw new InvalidOperationException();
 }
 static object Geometry(Item item,Window w){
  try{
   var b=item.el.Current.BoundingRectangle;
   Rect r;
   if(!GetWindowRect(w.h,out r)||IsIconic(w.h)||b.IsEmpty)return null;
   // Le posizioni sono fisiche nel desktop virtuale, con origine anche negativa.
   int l=Math.Max(r.left,(int)Math.Ceiling(b.Left)), t=Math.Max(r.top,(int)Math.Ceiling(b.Top));
   int right=Math.Min(r.right,(int)Math.Floor(b.Right)), bottom=Math.Min(r.bottom,(int)Math.Floor(b.Bottom));
   if(right<=l||bottom<=t)return null;
   return new{id=item.id, name=item.name, kind=item.kind, x=l+(right-l)/2, y=t+(bottom-t)/2, width=right-l,height=bottom-t};
  }catch{return null;}
 }
 static object InspectPoint(Window w,Req req,List<Item> items){
  // Verifica in sola lettura. Non sposta il cursore e non esegue input.
  Rect r;
  if(!req.x.HasValue||!req.y.HasValue||IsIconic(w.h)||!GetWindowRect(w.h,out r))return new{ok=false};
  int x=req.x.Value,y=req.y.Value;
  if(x<r.left||x>=r.right||y<r.top||y>=r.bottom)return new{ok=false};
  PhysicalPoint p=new PhysicalPoint{x=x,y=y};
  if(GetAncestor(WindowFromPoint(p),2)!=w.h)return new{ok=false};
  var e=AutomationElement.FromPoint(new System.Windows.Point(x,y));
  var c=e.Current;
  if(c.ProcessId!=w.pid||c.IsOffscreen||c.IsPassword||!c.IsEnabled||blocked.IsMatch(c.Name??"")||
     sensitive.IsMatch(c.Name??"")||sensitive.IsMatch(c.AutomationId??""))return new{ok=false};
  var matches=items.Where(i=>i.el.GetRuntimeId().SequenceEqual(e.GetRuntimeId())).ToArray();
  if(Inspect(w.h,req.restrictPid).key!=req.win||GetAncestor(WindowFromPoint(p),2)!=w.h)return new{ok=false};
  return new{ok=true,id=matches.Length==1?matches[0].id:"",hwnd=w.h.ToInt64()};
 }
 static object Run(Req r){
  var windows=Windows(r.restrictPid);
  if(r.op=="list")return new {windows=windows.Select(w=>new{key=w.key,title=w.title,app=w.app,instance=w.instance,focus=w.h==GetForegroundWindow()}).ToArray()};
  var w0=windows.Single(w=>w.key==r.win);
  if(r.op=="focus"){
   CheckInput(r);
   if(IsIconic(w0.h))ShowWindowAsync(w0.h,9);
   SetForegroundWindow(w0.h);System.Threading.Thread.Sleep(85);
   return new {ok=GetForegroundWindow()==w0.h};
  }
  if(r.op=="read")return VisibleText(w0,r);
  var items=Controls(w0);
  if(r.op=="point")return InspectPoint(w0,r,items);
  if(r.op=="scan"){
   var result=items.Select(i=>Geometry(i,w0)).Where(i=>i!=null).ToArray();
   if(Inspect(w0.h,r.restrictPid).key!=r.win)throw new InvalidOperationException();
   return new {items=result};
  }
  if(r.op!="act")throw new InvalidOperationException();
  var x=items.Single(i=>i.id==r.id);
  if(Inspect(w0.h,r.restrictPid).key!=r.win||x.el.Current.IsOffscreen||!x.el.Current.IsEnabled||x.el.Current.IsPassword)throw new Exception();
  CheckInput(r);
  switch(x.kind){
   case "scrivi":
    if(String.IsNullOrWhiteSpace(r.text)||r.text.Length>350||Clean(r.text)!=r.text||sensitive.IsMatch(r.text)||Regex.IsMatch(r.text,@"\d{7}|^[=+@]|://|^sk-"))throw new Exception();
    var field=(ValuePattern)x.pattern;
    if(field.Current.Value!="")throw new Exception();
    field.SetValue(r.text);return new{ok=field.Current.Value==r.text};
   case "seleziona":((SelectionItemPattern)x.pattern).Select();break;
   case "premi":((InvokePattern)x.pattern).Invoke();break;
   case "commuta":((TogglePattern)x.pattern).Toggle();break;
   case "espandi":((ExpandCollapsePattern)x.pattern).Expand();break;
   case "su":case "giù":((ScrollPattern)x.pattern).Scroll(ScrollAmount.NoAmount,x.kind=="su"?ScrollAmount.LargeDecrement:ScrollAmount.LargeIncrement);break;
   default:throw new Exception();
  }
  return new{ok=true};
 }
 [MTAThread] static void Main(){
  Console.InputEncoding=new UTF8Encoding(false);Console.OutputEncoding=new UTF8Encoding(false);
  try{if(!SetProcessDpiAwarenessContext(new IntPtr(-4)))SetProcessDPIAware();}catch(EntryPointNotFoundException){SetProcessDPIAware();}
  try{var r=json.Deserialize<Req>(Console.ReadLine());Console.WriteLine(json.Serialize(Run(r)));}
  catch{Console.WriteLine("{\"ok\":false}");}
 }
}
