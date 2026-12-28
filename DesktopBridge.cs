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
 [DllImport("user32.dll")] static extern bool IsChild(IntPtr parent,IntPtr child);
 static IntPtr ActiveRoot(){
  // InvokePattern su WinForms può lasciare in primo piano un HWND figlio.
  // Solo GA_ROOT nello stesso processo. Non risalire al proprietario di
  // dialoghi, popup o finestre di un altro processo.
  var h=GetForegroundWindow();
  var root=GetAncestor(h,2);
  if(h==root||h==IntPtr.Zero)return h;
  uint a,b;
  if(root!=IntPtr.Zero&&IsChild(root,h)&&GetWindowThreadProcessId(h,out a)!=0&&
     GetWindowThreadProcessId(root,out b)!=0&&a==b&&a!=0)return root;
  return IntPtr.Zero;
 }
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
 public class Req {public bool independent;public string op{get;set;}public string win{get;set;} public string id{get;set;}public string text{get;set;}public int restrictPid{get;set;}public int? x{get;set;}public int? y{get;set;}public uint? since{get;set;}public string fingerprint{get;set;}}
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
 class GeometryInfo { public string id,name,kind; public int x,y,width,height; }
 static GeometryInfo Geometry(Item item,Window w){
  try{
   var b=item.el.Current.BoundingRectangle;
   Rect r;
   if(!GetWindowRect(w.h,out r)||IsIconic(w.h)||b.IsEmpty)return null;
   // Le posizioni sono fisiche nel desktop virtuale, con origine anche negativa.
   int l=Math.Max(r.left,(int)Math.Ceiling(b.Left)), t=Math.Max(r.top,(int)Math.Ceiling(b.Top));
   int right=Math.Min(r.right,(int)Math.Floor(b.Right)), bottom=Math.Min(r.bottom,(int)Math.Floor(b.Bottom));
   if(right<=l||bottom<=t)return null;
   return new GeometryInfo{id=item.id, name=item.name, kind=item.kind, x=l+(right-l)/2, y=t+(bottom-t)/2, width=right-l,height=bottom-t};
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
 // Il gesto fisico accetta solo un id restituito da scan. Mai coordinate dal modello.
 [StructLayout(LayoutKind.Sequential)] struct Mouse { public int x,y; public uint data,flags,time; public UIntPtr extra; }
 [StructLayout(LayoutKind.Sequential)] struct Key { public ushort code,scan; public uint flags,time; public UIntPtr extra; }
 [StructLayout(LayoutKind.Explicit)] struct Payload {
  [FieldOffset(0)] public Mouse mouse;
  [FieldOffset(0)] public Key key;
 }
 [StructLayout(LayoutKind.Sequential)] struct Input { public uint type; public Payload value; }
 [DllImport("user32.dll")] static extern uint SendInput(uint count,Input[] inputs,int size);
 [DllImport("user32.dll")] static extern bool GetCursorPos(out PhysicalPoint p);
 [DllImport("user32.dll")] static extern short GetAsyncKeyState(int vk);
 [DllImport("user32.dll")] static extern int GetSystemMetrics(int index);
 [DllImport("user32.dll")] static extern IntPtr MonitorFromPoint(PhysicalPoint pt,uint flags);
 static void Require(bool ok){if(!ok)throw new InvalidOperationException();}
 static Input Pointer(uint flags,int x=0,int y=0,uint data=0){
  return new Input{value=new Payload{mouse=new Mouse{x=x,y=y,data=data,flags=flags}}};
 }
 static Input Unicode(char c,bool up){
  return new Input{type=1,value=new Payload{key=new Key{scan=c,flags=up?6u:4u}}};
 }
 static int Absolute(int x,int origin,int size){
  Require(size>0&&size<=65536&&x>=origin&&x<origin+size);
  return (int)(((long)(x-origin)*65536+32768)/size);
 }
 static bool SafeText(string text){
  if(String.IsNullOrWhiteSpace(text)||text.Length>350)return false;
  string bmp=Regex.Replace(text,@"[\uD800-\uDBFF][\uDC00-\uDFFF]","X");
  return Clean(bmp)==bmp&&!sensitive.IsMatch(text)&&!blocked.IsMatch(text)&&
   !Regex.IsMatch(text,@"(?i)\d{7}|^[=+@]|://|^sk-|(?:javascript|data|file|shell|vbscript):|[\p{Cc}\p{Cf}]|(?:^|\s)(?:cmd|pwsh|powershell|wscript|cscript|mshta|rundll32)(?:\.exe)?\b");
 }
 static bool Scroll(Item it){return it.kind=="su"||it.kind=="giù";}
 static Regex protectedInput=new Regex(@"(?i)\b(?:terminal|console|prompt|esegui|run|shell|script|developer tools|devtools|command|authenticator|passphrase|pin|token|credenziali|credit card|log in|ssh)\b");
 static void VerifyHit(Window w,Item it,PhysicalPoint target){
  Require(GetAncestor(WindowFromPoint(target),2)==w.h&&MonitorFromPoint(target,0)!=IntPtr.Zero);
  var hit=AutomationElement.FromPoint(new System.Windows.Point(target.x,target.y));
  var id=it.el.GetRuntimeId();
  // Per la rotellina il punto può cadere sopra una riga del contenitore.
  for(int n=0;n<16&&hit!=null;n++){
   var c=hit.Current;
   string label=Clean(c.Name)+" "+Clean(c.AutomationId);
   Require(c.ProcessId==w.pid&&c.IsEnabled&&!c.IsPassword&&!c.IsOffscreen&&
     !sensitive.IsMatch(label)&&!blocked.IsMatch(label)&&!protectedInput.IsMatch(label));
   if(hit.GetRuntimeId().SequenceEqual(id))return;
   Require(Scroll(it)||c.ControlType==ControlType.Text||c.ControlType==ControlType.Image);
   object nested;
   Require(!hit.TryGetCurrentPattern(ScrollPattern.Pattern,out nested)||!((ScrollPattern)nested).Current.VerticallyScrollable);
   hit=TreeWalker.RawViewWalker.GetParent(hit);
  }
  throw new InvalidOperationException();
 }
 class Gesture {
  public Window window;
  public Req req;
  public PhysicalPoint at,target;
  // Un clic su un bersaglio completamente visibile può attivare la finestra
  // come farebbe un utente. La digitazione richiede sempre il focus effettivo.
  public IntPtr foreground;
  static readonly int[] held={1,2,4,5,6,16,17,18,27,91,92};
  public void Guard(bool onTarget){
   uint pid;
   PhysicalPoint p;
   Require(foreground!=IntPtr.Zero&&ActiveRoot()==foreground&&
    GetWindowThreadProcessId(window.h,out pid)!=0&&pid==window.pid&&
    Title(window.h)==window.title&&!IsIconic(window.h)&&IsWindowVisible(window.h));
   Require(GetAncestor(WindowFromPoint(target),2)==window.h);
   Require(GetCursorPos(out p)&&p.x==at.x&&p.y==at.y);
   if(onTarget)Require(at.x==target.x&&at.y==target.y&&GetAncestor(WindowFromPoint(p),2)==window.h);
   foreach(int key in held)Require((GetAsyncKeyState(key)&0x8000)==0);
   CheckInput(req);
  }
  public void Send(bool onTarget,params Input[] packets){
   int size=Marshal.SizeOf(typeof(Input));
   Guard(onTarget);
   // LastInputInfo segnala anche i nostri eventi. Accettiamo solo il loro tick.
   // Windows può assegnare alle battute il tick di consegna. Inizia il
   // piccolo gruppo all'inizio del tick e riverifica l'input prima di inviarlo.
   if(packets[0].type==1){
    int prev=Environment.TickCount;
    // Sleep(1) può riprendere alla fine del tick successivo. Allinea
    // solo i piccoli gruppi di tasti, senza accettare tick estranei.
    var clock=Stopwatch.StartNew();
    while(Environment.TickCount==prev&&clock.ElapsedMilliseconds<22)
     System.Threading.Thread.SpinWait(640);
    Require(Environment.TickCount!=prev);
    Guard(onTarget);
   }
   var tick=unchecked((uint)Environment.TickCount);
   for(int i=0;i<packets.Length;i++){
    if(packets[i].type==1)packets[i].value.key.time=tick;
    else packets[i].value.mouse.time=tick;
   }
   uint sent=SendInput((uint)packets.Length,packets,size);
   if(sent!=packets.Length){
    // Down/up nello stesso blocco. Se interrotto inviamo solo il rilascio mancante.
    if((sent&1)!=0&&sent<packets.Length)SendInput(1,new[]{packets[sent]},size);
    throw new InvalidOperationException();
   }
   req.since=tick;
   CheckInput(req);
  }
  // Adattato da Opensky app/pointer.js (vedi THIRD_PARTY_NOTICES.md).
  // Non confinare il cursore. Se la persona interviene ha sempre la precedenza.
  PhysicalPoint home;
  bool borrowed;
  public void ReturnPointer(){
   if(!borrowed)return;
   borrowed=false;
   try{
    if(MonitorFromPoint(home,0)==IntPtr.Zero)return;
    PhysicalPoint now;
    var packet=Pointer(0xc001,Absolute(home.x,GetSystemMetrics(76),GetSystemMetrics(78)),
                              Absolute(home.y,GetSystemMetrics(77),GetSystemMetrics(79)));
    foreach(int key in held)if((GetAsyncKeyState(key)&0x8000)!=0)return;
    if(!GetCursorPos(out now)||now.x!=target.x||now.y!=target.y)return;
    CheckInput(req);
    SendInput(1,new[]{packet},Marshal.SizeOf(typeof(Input)));
   }catch(Exception){ /* Il gesto precedente non va mai ripetuto. */ }
  }
  public void Move(){
   int left=GetSystemMetrics(76),top=GetSystemMetrics(77),width=GetSystemMetrics(78),height=GetSystemMetrics(79);
   var start=at;
   if(req.independent){
    if(start.x!=target.x||start.y!=target.y){
     home=at;
     borrowed=true;
     Send(false,Pointer(0xc001,Absolute(target.x,left,width),Absolute(target.y,top,height)));
     at=target;
     System.Threading.Thread.Sleep(16);
    }
    Guard(true);
    return;
   }
   int count=Math.Min(30,10+(Math.Abs(target.x-at.x)+Math.Abs(target.y-at.y))/60);
   for(int i=1;i<=count;i++){
    double t=(double)i/count;
    t=t*t*(3-2*t);
    int x=start.x+(int)Math.Round((target.x-start.x)*t);
    int y=start.y+(int)Math.Round((target.y-start.y)*t);
    if(x==at.x&&y==at.y)continue;
    var next=new PhysicalPoint{x=x,y=y};
    if(MonitorFromPoint(next,0)==IntPtr.Zero)continue; // Spazio vuoto tra monitor.
    Send(false,Pointer(0xc001,Absolute(x,left,width),Absolute(y,top,height)));
    at=next;
    System.Threading.Thread.Sleep(12);
   }
   Guard(true);
  }
  public void Type(Item it){
   var field=(ValuePattern)it.pattern;
   var text=req.text;
   // Ogni piccolo gruppo è autorizzato solo nel campo che ha ricevuto il clic.
   for(int start=0;;){
    Guard(true);
    var focus=AutomationElement.FocusedElement;
    Require(focus!=null&&focus.GetRuntimeId().SequenceEqual(it.el.GetRuntimeId())&&
     focus.Current.ProcessId==window.pid&&!focus.Current.IsPassword&&focus.Current.IsEnabled&&
     focus.Current.HasKeyboardFocus&&!field.Current.IsReadOnly&&field.Current.Value==text.Substring(0,start));
    if(start==text.Length)return;
    VerifyHit(window,it,target);
    var packets=new List<Input>();
    int end=Math.Min(start+4,text.Length);
    if(Char.IsHighSurrogate(text[end-1]))end++;
    for(;start<end;start++){
     packets.Add(Unicode(text[start],false));
     packets.Add(Unicode(text[start],true));
    }
    Send(true,packets.ToArray());
    System.Threading.Thread.Sleep(20);
   }
  }
 }
 // Solo PagSu/PagGiù, senza scorciatoie, nel testo in sola lettura
 // che possiede già il focus. Nessun clic per cambiare destinazione.
 static void ReadOnlyTarget(Window w,Item item){
  var e=AutomationElement.FocusedElement;
  Require(e!=null&&e.GetRuntimeId().SequenceEqual(item.el.GetRuntimeId()));
  var c=e.Current;
  Require(c.ProcessId==w.pid&&c.HasKeyboardFocus&&c.IsEnabled&&!c.IsOffscreen&&!c.IsPassword&&
    (c.ControlType==ControlType.Document||c.ControlType==ControlType.Edit)&&!Protected(c.Name));
  // WinForms può restituire l'handle decimale del controllo come ID tecnico.
  // L'eccezione non si applica al nome visibile o ad altri identificativi.
  Require(!Protected(c.AutomationId)||(c.NativeWindowHandle!=0&&
   c.AutomationId==c.NativeWindowHandle.ToString(System.Globalization.CultureInfo.InvariantCulture)));
  object pattern;
  if(e.TryGetCurrentPattern(ValuePattern.Pattern,out pattern))
   Require(((ValuePattern)pattern).Current.IsReadOnly);
  else{
   Require(e.TryGetCurrentPattern(TextPattern.Pattern,out pattern));
   Require(true.Equals(((TextPattern)pattern).DocumentRange.GetAttributeValue(TextPattern.IsReadOnlyAttribute)));
  }
 }
 static Input Page(bool up,bool release){
  return new Input{type=1,value=new Payload{key=new Key{code=(ushort)(up?0x21:0x22),flags=release?3u:1u}}};
 }
 static object Drive(Window w,Req req,List<Item> items){
  Require(req.since.HasValue&&!req.x.HasValue&&!req.y.HasValue&&!IsIconic(w.h)&&
    !protectedInput.IsMatch(w.title+" "+w.app));
  var initial=items.Single(i=>i.id==req.id);
  var box=Geometry(initial,w);
  Require(box!=null&&box.width>2&&box.height>2);
  Require(initial.kind=="scrivi"?SafeText(req.text):String.IsNullOrEmpty(req.text));
  bool hover=req.op=="hover";
  if(hover)Require(ActiveRoot()==w.h&&!Scroll(initial)&&
   GetAncestor(WindowFromPoint(new PhysicalPoint{x=box.x,y=box.y}),2)==w.h);
  var gesture=new Gesture{window=w,req=req,target=new PhysicalPoint{x=box.x,y=box.y}};
  Require(GetCursorPos(out gesture.at));
  CheckInput(req);
  if(req.op=="pagina"){
   Require(Scroll(initial)&&ActiveRoot()==w.h);
   gesture.foreground=w.h;
   gesture.Guard(false);
   ReadOnlyTarget(w,initial);
   var pattern=(ScrollPattern)initial.pattern;
   var pos=pattern.Current.VerticalScrollPercent;
   bool backward=initial.kind=="su";
   Require(pos>=0&&(backward?pos>0:pos<100));
   VerifyHit(w,initial,gesture.target);
   ReadOnlyTarget(w,initial);
   gesture.Send(false,Page(backward,false),Page(backward,true));
   System.Threading.Thread.Sleep(110);
   gesture.Guard(false);
   ReadOnlyTarget(w,initial);
   var moved=pattern.Current.VerticalScrollPercent;
   Require(moved>=0&&(backward?moved<pos:moved>pos));
   return new{ok=true};
  }
  // Nessun clic per scoprire una finestra coperta. Se il punto è coperto
  // o occorre la rotellina, richiedi il normale passaggio in primo piano.
  if(!hover&&ActiveRoot()!=w.h&&(Scroll(initial)||GetAncestor(WindowFromPoint(gesture.target),2)!=w.h)){
   if(!SetForegroundWindow(w.h))return new{ok=false};
   System.Threading.Thread.Sleep(90);
   Require(ActiveRoot()==w.h);
  }
  gesture.foreground=hover?w.h:ActiveRoot();
  gesture.Guard(false);
  VerifyHit(w,initial,gesture.target);
  // Controllo accessibile. L'identità, l'area, il focus e l'input sono
  // stati verificati come nel gesto fisico. Nessun secondo tentativo.
  if(req.independent&&!Scroll(initial)){
   gesture.Guard(false);
   return Act(w,req,items,gesture);
  }
  try{
  gesture.Move();
  // Hover, focus o ridisegno possono aver cambiato il controllo dopo la proposta.
  Require(Inspect(w.h,req.restrictPid).key==req.win);
  var it=Controls(w).Single(i=>i.id==req.id);
  var now=Geometry(it,w);
  Require(now!=null&&now.x==box.x&&now.y==box.y&&now.width==box.width&&now.height==box.height);
  VerifyHit(w,it,gesture.target);
  if(hover)return new{ok=true};
  if(Scroll(it)){
   var scroll=(ScrollPattern)it.pattern;
   double before=scroll.Current.VerticalScrollPercent;
   bool up=it.kind=="su";
   Require(before>=0&&(up?before>0:before<100));
   Require(gesture.foreground==w.h);
   gesture.Send(true,Pointer(0x800,0,0,up?120u:unchecked((uint)-120)));
   System.Threading.Thread.Sleep(110);
   gesture.Guard(true);
   double after=scroll.Current.VerticalScrollPercent;
   Require(after>=0&&(up?after<before:after>before));
  }else{
   if(it.kind=="scrivi")Require(((ValuePattern)it.pattern).Current.Value=="");
   gesture.Send(true,Pointer(2),Pointer(4));
   if(it.kind=="scrivi"){
    System.Threading.Thread.Sleep(75);
    gesture.foreground=w.h;
    gesture.Type(it);
   }
  }
  return new{ok=true};
  }finally{gesture.ReturnPointer();}
 }
 // Cattura solo il client della finestra autorizzata. Nessuna copia dal desktop.
 [DllImport("user32.dll")] static extern bool GetClientRect(IntPtr h,out Rect r);
 [DllImport("user32.dll")] static extern bool ClientToScreen(IntPtr h,ref PhysicalPoint point);
 [DllImport("user32.dll")] static extern bool PrintWindow(IntPtr h,IntPtr dc,uint flags);
 [DllImport("user32.dll")] static extern bool GetWindowDisplayAffinity(IntPtr h,out uint affinity);
 [DllImport("user32.dll")] static extern bool IsWindowEnabled(IntPtr h);
 [DllImport("user32.dll",CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr h,StringBuilder name,int n);
 static bool Protected(string label){
  return blocked.IsMatch(label)||sensitive.IsMatch(label)||protectedInput.IsMatch(label)||
   Regex.IsMatch(label,@"(?i)\b(?:jarvis desktop|jarvis sul pc|gestore password|password manager|login|[0-9]{6,}|sk-[\w-]{12,})\b");
 }
 static System.Drawing.Rectangle Client(Window w,Req req){
  CheckInput(req);
  Require(ActiveRoot()==w.h&&!IsIconic(w.h)&&IsWindowEnabled(w.h)&&
    Inspect(w.h,req.restrictPid).key==req.win&&!Protected(w.title)&&!Protected(w.app));
  uint affinity;
  Require(GetWindowDisplayAffinity(w.h,out affinity)&&affinity==0);
  Rect r;
  Require(GetClientRect(w.h,out r)&&r.right>=16&&r.bottom>=16&&
    r.right<=8192&&r.bottom<=8192&&(long)r.right*r.bottom<=12582912);
  var origin=new PhysicalPoint();
  Require(ClientToScreen(w.h,ref origin));
  return new System.Drawing.Rectangle(origin.x,origin.y,r.right,r.bottom);
 }
 static void CheckSecrets(Window w){
  var root=AutomationElement.FromHandle(w.h);
  var passwords=new AndCondition(new PropertyCondition(AutomationElement.IsPasswordProperty,true),
    new PropertyCondition(AutomationElement.IsOffscreenProperty,false));
  Require(root!=null&&!root.Current.IsPassword&&root.FindFirst(TreeScope.Descendants,passwords)==null);
 }
 static string Fingerprint(System.Drawing.Bitmap bmp,string key,System.Drawing.Rectangle client){
  var data=bmp.LockBits(new System.Drawing.Rectangle(0,0,bmp.Width,bmp.Height),
     System.Drawing.Imaging.ImageLockMode.ReadOnly,System.Drawing.Imaging.PixelFormat.Format32bppRgb);
  try{
   Require(data.Stride==bmp.Width*4);
   byte[] pixels=new byte[data.Stride*bmp.Height];
   Marshal.Copy(data.Scan0,pixels,0,pixels.Length);
   bool varied=false;
   for(int i=0;i<pixels.Length;i+=4){
    pixels[i+3]=0; // byte di riempimento GDI
    if(!varied&&(pixels[i]!=pixels[0]||pixels[i+1]!=pixels[1]||pixels[i+2]!=pixels[2]))varied=true;
   }
   Require(varied); // applicazioni che non consentono PrintWindow
   using(var sha=SHA256.Create())
    return Id(key+"|"+client.X+"|"+client.Y+"|"+client.Width+"|"+client.Height+"|"+
     Convert.ToBase64String(sha.ComputeHash(pixels)));
  }finally{bmp.UnlockBits(data);}
 }
 static object Preview(System.Drawing.Bitmap bmp,System.Drawing.Rectangle r,string hash){
  double scale=Math.Min(1,Math.Min(1280.0/r.Width,800.0/r.Height));
  for(int n=0;n<5;n++,scale*=.75){
   int width=Math.Max(1,(int)Math.Round(r.Width*scale)),height=Math.Max(1,(int)Math.Round(r.Height*scale));
   using(var rgb=new System.Drawing.Bitmap(width,height,System.Drawing.Imaging.PixelFormat.Format24bppRgb))
   using(var stream=new System.IO.MemoryStream()){
    using(var g=System.Drawing.Graphics.FromImage(rgb)){
     g.InterpolationMode=System.Drawing.Drawing2D.InterpolationMode.HighQualityBicubic;
     g.DrawImage(bmp,new System.Drawing.Rectangle(0,0,width,height),0,0,r.Width,r.Height,System.Drawing.GraphicsUnit.Pixel);
    }
    rgb.Save(stream,System.Drawing.Imaging.ImageFormat.Png);
    if(stream.Length<=960*1024)return new {ok=true,image=Convert.ToBase64String(stream.ToArray()),width,height,
      left=r.X,top=r.Y,clientWidth=r.Width,clientHeight=r.Height,fingerprint=hash};
   }
  }
  throw new InvalidOperationException();
 }
 class FrameChanged:Exception {}
 static object Capture(Window w,Req req){
  var r=Client(w,req);
  CheckSecrets(w);
  using(var bmp=new System.Drawing.Bitmap(r.Width,r.Height,System.Drawing.Imaging.PixelFormat.Format32bppRgb)){
   using(var g=System.Drawing.Graphics.FromImage(bmp)){
    IntPtr dc=g.GetHdc();
    try{Require(PrintWindow(w.h,dc,3));}finally{g.ReleaseHdc(dc);} // PW_CLIENTONLY | PW_RENDERFULLCONTENT
   }
   CheckSecrets(w);
   string hash=Fingerprint(bmp,w.key,r);
   object output=null;
   if(req.op=="snapshot")output=Preview(bmp,r,hash);
   else if(hash!=req.fingerprint)throw new FrameChanged();
   Require(r==Client(w,req));
   return output;
  }
 }
 static void Canvas(Window w,Req req,PhysicalPoint p){
  var r=Client(w,req);
  r.Inflate(-3,-3);
  Require(r.Contains(p.x,p.y)&&MonitorFromPoint(p,0)!=IntPtr.Zero);
  var handle=WindowFromPoint(p);
  uint pid;
  Require(GetAncestor(handle,2)==w.h&&GetWindowThreadProcessId(handle,out pid)!=0&&pid==w.pid&&IsWindowEnabled(handle));
  var cls=new StringBuilder(240);
  Require(GetClassName(handle,cls,cls.Capacity)>0&&!Protected(cls.ToString())&&
   !Regex.IsMatch(cls.ToString(),@"(?i)richedit|edit|combobox|button|terminal|console|credential|password"));
  // Una superficie grafica può avere solo la finestra o un riquadro di
  // accessibilità. Un elemento azionabile deve invece passare da drive.
  var hit=AutomationElement.FromPoint(new System.Windows.Point(p.x,p.y));
  for(int i=0;hit!=null&&i<32;i++){
   var c=hit.Current;
   Require(c.ProcessId==w.pid&&!c.IsPassword&&c.IsEnabled&&!c.IsOffscreen&&
     !Protected(Clean(c.Name))&&!Protected(Clean(c.AutomationId)));
   var t=c.ControlType;
   Require(t==ControlType.Window||t==ControlType.Pane||t==ControlType.Custom||
     t==ControlType.Document||t==ControlType.Group||t==ControlType.Image);
   object ignored;
   foreach(var pattern in new[]{InvokePattern.Pattern,TogglePattern.Pattern,SelectionItemPattern.Pattern,
                               ExpandCollapsePattern.Pattern,ValuePattern.Pattern})
    Require(!hit.TryGetCurrentPattern(pattern,out ignored));
   if(c.NativeWindowHandle==w.h.ToInt32())return;
   hit=TreeWalker.RawViewWalker.GetParent(hit);
  }
  throw new InvalidOperationException();
 }
 static object Visual(Window w,Req req){
  Require(String.IsNullOrEmpty(req.id)&&String.IsNullOrEmpty(req.text));
  if(req.op=="snapshot"){
   Require(!req.x.HasValue&&!req.y.HasValue&&String.IsNullOrEmpty(req.fingerprint));
   return Capture(w,req);
  }
  Require(req.op=="visual"&&req.since.HasValue&&req.x.HasValue&&req.y.HasValue&&
    Regex.IsMatch(req.fingerprint??"",@"\A[A-F0-9]{64}\z"));
  var p=new PhysicalPoint{x=req.x.Value,y=req.y.Value};
  var gesture=new Gesture{window=w,req=req,target=p,foreground=w.h};
  string reason="interrupted";
  bool moved=false;
  try{
   Require(GetCursorPos(out gesture.at));
   gesture.Guard(false);
   reason="target";
   Canvas(w,req,p);
   Capture(w,req);
   reason="interrupted";
   gesture.Guard(false);
   gesture.Move();
   moved=true;
   System.Threading.Thread.Sleep(90);
   gesture.Guard(true);
   reason="target";
   Canvas(w,req,p);
   Capture(w,req);
   // PrintWindow può richiedere tempo. Verifica nuovamente anche l'oggetto
   // sotto il punto, per escludere un nuovo elemento interattivo sovrapposto.
   Canvas(w,req,p);
   reason="interrupted";
   gesture.Guard(true);
   reason="unverified";
   gesture.Send(true,Pointer(2),Pointer(4));
   return new{ok=true};
  }catch(FrameChanged){return new{ok=false,reason=moved?"hover":"frame"};}
  catch(Exception){return new{ok=false,reason=reason};}
  finally{gesture.ReturnPointer();}
 }
 static object Run(Req r){
  r.independent=r.op=="drive_independent"||r.op=="visual_independent";
  if(r.independent)r.op=r.op.Substring(0,r.op.IndexOf('_'));
  var windows=Windows(r.restrictPid);
  if(r.op=="list")return new {windows=windows.Select(w=>new{key=w.key,title=w.title,app=w.app,instance=w.instance,focus=w.h==ActiveRoot()}).ToArray()};
  var w0=windows.Single(w=>w.key==r.win);
  if(r.op=="focus"){
   CheckInput(r);
   if(IsIconic(w0.h))ShowWindowAsync(w0.h,9);
   SetForegroundWindow(w0.h);System.Threading.Thread.Sleep(85);
   return new {ok=ActiveRoot()==w0.h};
  }
  if(r.op=="snapshot"||r.op=="visual")return Visual(w0,r);
  if(r.op=="read")return VisibleText(w0,r);
  var items=Controls(w0);
  if(r.op=="drive"||r.op=="hover"||r.op=="pagina")return Drive(w0,r,items);
  if(r.op=="point")return InspectPoint(w0,r,items);
  if(r.op=="scan"){
   var result=items.Select(i=>Geometry(i,w0)).Where(i=>i!=null).ToArray();
   if(Inspect(w0.h,r.restrictPid).key!=r.win)throw new InvalidOperationException();
   return new {items=result};
  }
  if(r.op!="act")throw new InvalidOperationException();
  return Act(w0,r,items,null);
 }
 // Il proxy UIA WinForms può attivare una finestra durante SetValue o Invoke.
 // Solo per controlli nativi già autorizzati di una finestra non in primo piano.
 // Dopo un invio, neppure un timeout autorizza un secondo gesto.
 [DllImport("user32.dll",EntryPoint="GetWindowLongW",ExactSpelling=true)]
 static extern int StileWinForms(IntPtr h,int index);
 [DllImport("user32.dll",EntryPoint="SendMessageTimeoutW",CharSet=CharSet.Unicode,ExactSpelling=true)]
 static extern IntPtr MessaggioWinForms(IntPtr h,uint msg,UIntPtr wp,string value,uint flags,uint timeout,out UIntPtr result);
 static bool AzioneWinForms(Window w,Req req,Item x,Gesture guard){
  var prima=ActiveRoot();
  if(prima==w.h)return false;
  bool scrivi=x.kind=="scrivi";
  if(!scrivi&&x.kind!="premi")return false;
  var child=new IntPtr(x.el.Current.NativeWindowHandle);
  if(child==IntPtr.Zero||child==w.h)return false;
  var cls=new StringBuilder(160);
  if(GetClassName(child,cls,cls.Capacity)==0)return false;
  var nome=cls.ToString();
  if(!Regex.IsMatch(nome,scrivi?@"^WindowsForms\d+\.EDIT\..+$":@"^WindowsForms\d+\.BUTTON\..+$",RegexOptions.IgnoreCase))return false;
  if(x.el.Current.ControlType!=(scrivi?ControlType.Edit:ControlType.Button))return false;
  uint pid;
  Require(IsChild(w.h,child)&&GetAncestor(child,2)==w.h&&GetWindowThreadProcessId(child,out pid)!=0&&pid==w.pid);
  Require(!IsIconic(w.h)&&IsWindowEnabled(w.h)&&IsWindowEnabled(child)&&IsWindowVisible(child));
  int style=StileWinForms(child,-16);
  Require((style&0x40000000)!=0); // WS_CHILD
  const uint flags=0x23; // SMTO_BLOCK | SMTO_ABORTIFHUNG | SMTO_ERRORONEXIT
  UIntPtr result;
  if(scrivi){
   var field=(ValuePattern)x.pattern;
   Require((style&0x820)==0&&!field.Current.IsReadOnly); // ES_PASSWORD e ES_READONLY
   Require(MessaggioWinForms(child,0x000E,UIntPtr.Zero,null,flags,550,out result)!=IntPtr.Zero&&result==UIntPtr.Zero);
   Require(field.Current.Value=="");
  }
  var current=x.el.Current;
  Require(current.NativeWindowHandle==child.ToInt32()&&current.ProcessId==w.pid&&current.IsEnabled&&
          !current.IsPassword&&!current.IsOffscreen&&Clean(current.Name)==x.name&&
          Inspect(w.h,req.restrictPid).key==req.win&&ActiveRoot()==prima);
  Require(GetWindowThreadProcessId(child,out pid)!=0&&pid==w.pid&&GetAncestor(child,2)==w.h&&StileWinForms(child,-16)==style);
  if(guard!=null)guard.Guard(false);
  CheckInput(req);
  // WM_SETTEXT oppure BM_CLICK esclusivamente sul controllo selezionato.
  Require(MessaggioWinForms(child,scrivi?0x000Cu:0x00F5u,UIntPtr.Zero,scrivi?req.text:null,flags,750,out result)!=IntPtr.Zero);
  if(scrivi)Require(result!=UIntPtr.Zero);
  return true;
 }
 static object Act(Window w0,Req r,List<Item> items,Gesture guard){
  var x=items.Single(i=>i.id==r.id);
  if(Inspect(w0.h,r.restrictPid).key!=r.win||x.el.Current.IsOffscreen||!x.el.Current.IsEnabled||x.el.Current.IsPassword)throw new Exception();
  if(guard!=null)guard.Guard(false);
  CheckInput(r);
  switch(x.kind){
   case "scrivi":
    if(String.IsNullOrWhiteSpace(r.text)||r.text.Length>350||Clean(r.text)!=r.text||sensitive.IsMatch(r.text)||Regex.IsMatch(r.text,@"\d{7}|^[=+@]|://|^sk-"))throw new Exception();
    var field=(ValuePattern)x.pattern;
    if(field.Current.Value!="")throw new Exception();
    if(guard!=null)guard.Guard(false);
    if(!AzioneWinForms(w0,r,x,guard))field.SetValue(r.text);
    // Chromium can acknowledge SetValue before its accessibility tree has caught up.
    // Poll only the same field. Never repeat the write or accept a different value.
    var sinceWrite=Stopwatch.StartNew();
    for(;;){
     var observed=field.Current.Value;
     if(observed==r.text)return new{ok=true};
     if(observed!=""||sinceWrite.ElapsedMilliseconds>=350)return new{ok=false};
     System.Threading.Thread.Sleep(20);
    }
   case "seleziona":((SelectionItemPattern)x.pattern).Select();break;
   case "premi":if(!AzioneWinForms(w0,r,x,guard))((InvokePattern)x.pattern).Invoke();break;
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
