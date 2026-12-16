using System;
using System.Windows.Forms;
using System.Drawing;
using System.IO;
using System.Diagnostics;
class Inerte:Form {protected override bool ShowWithoutActivation {get{return true;}}}
class LabForm {
 static void Report(string name){Console.WriteLine(name);Console.Out.Flush();}
 // Solo con --drive-lab. Finestra visibile, dati fittizi, nessun accesso agli appunti.
 static void PhysicalLab(){
  var pid=Process.GetCurrentProcess().Id;
  var p=Cursor.Position;
  var area=Screen.FromPoint(p).Bounds;
  var f=new Form{Text="Laboratorio Jarvis "+pid,TopMost=true,ShowInTaskbar=false,
   StartPosition=FormStartPosition.Manual,Size=new Size(500,340),
   FormBorderStyle=FormBorderStyle.FixedToolWindow,AutoScaleMode=AutoScaleMode.None};
  f.Location=new Point(Math.Max(area.Left,Math.Min(p.X-250,area.Right-f.Width)),
                       Math.Max(area.Top,Math.Min(p.Y-160,area.Bottom-f.Height)));
  var b=new Button{Text="Verde",AccessibleName="Verde",Left=16,Top=62,Width=136,Height=44};
  var field=new TextBox{AccessibleName="Argomento",Left=16,Top=145,Width=212,MaxLength=350};
  var block=new Button{Text="Invia",AccessibleName="Invia",Left=16,Top=198};
  var password=new TextBox{AccessibleName="Nascosto",UseSystemPasswordChar=true,Left=112,Top=200};
  var list=new ListBox{AccessibleName="Elenco",Left=246,Top=62,Width=216,Height=220};
  for(int n=0;n<100;n++)list.Items.Add("Riga "+n);
  var title=new Label{Left=16,Top=16,Width=452,Height=40,Text="Jarvis verifica clic, tastiera e rotellina qui dentro.\nMuovi il mouse per interrompere la prova."};
  f.Controls.AddRange(new Control[]{title,b,field,block,password,list});
  b.MouseDown+=(s,e)=>Report("down");
  b.MouseUp+=(s,e)=>Report("up");
  b.Click+=(s,e)=>{b.Text="Blu";b.AccessibleName="Blu";Report("clic");};
  field.KeyPress+=(s,e)=>Report("key");
  field.TextChanged+=(s,e)=>{if(field.Text=="Caffè e tè Ω prova")Report("testo");};
  list.MouseWheel+=(s,e)=>Report(e.Delta<0?"wheel-down":"wheel-up");
  block.Click+=(s,e)=>Report("forbidden");
  password.TextChanged+=(s,e)=>Report("forbidden");
  var limit=new Timer{Interval=30000};limit.Tick+=(s,e)=>f.Close();limit.Start();
  f.Shown+=(s,e)=>{f.Activate();Report("OK");};
  Application.Run(f);
 }
 [System.Runtime.InteropServices.DllImport("user32.dll")] static extern bool SetProcessDpiAwarenessContext(IntPtr context);
 // L'unico pulsante UIA serve per dare il primo piano alla prova.
 // Il rettangolo centrale non ha un HWND né un'azione accessibile.
 static void VisualLab(bool nearCursor){
  try{SetProcessDpiAwarenessContext(new IntPtr(-4));}catch(EntryPointNotFoundException){}
  var f=new Form{Text="Laboratorio visivo Jarvis "+Process.GetCurrentProcess().Id,
   ClientSize=new Size(520,300),StartPosition=FormStartPosition.CenterScreen,
   FormBorderStyle=FormBorderStyle.FixedToolWindow,AutoScaleMode=AutoScaleMode.None,
   ShowInTaskbar=false,TopMost=true};
  if(nearCursor){
   var p=Cursor.Position;
   var area=Screen.FromPoint(p).WorkingArea;
   f.StartPosition=FormStartPosition.Manual;
   f.Location=new Point(Math.Max(area.Left,Math.Min(p.X-f.Width/2,area.Right-f.Width)),
                        Math.Max(area.Top,Math.Min(p.Y-f.Height/2,area.Bottom-f.Height)));
  }
  var activate=new Button{Text="Attiva",AccessibleName="Attiva",TabStop=false,
   Left=16,Top=12,Width=96,Height=32,FlatStyle=FlatStyle.Flat};
  activate.FlatAppearance.MouseOverBackColor=activate.BackColor;
  activate.Click+=(s,e)=>{f.Activate();Report("active");};
  f.Controls.Add(activate);
  var target=new Rectangle(120,72,280,156);
  bool changed=false;
  // Stesso bitmap a ogni ridisegno, senza variazioni di antialiasing fra i frame.
  var frames=new[]{new Bitmap(520,300),new Bitmap(520,300)};
  for(int n=0;n<frames.Length;n++){
   using(var g=Graphics.FromImage(frames[n])){
   g.Clear(SystemColors.Control);
   g.DrawString("Prova del clic sul disegno",f.Font,Brushes.Black,133,22);
   g.FillRectangle(n==1?Brushes.RoyalBlue:Brushes.SeaGreen,target);
   using(var font=new Font("Segoe UI",15,FontStyle.Bold))
   using(var format=new StringFormat{Alignment=StringAlignment.Center,LineAlignment=StringAlignment.Center})
    g.DrawString(n==1?"Blu":"Verde",font,Brushes.White,target,format);
   g.DrawString("Il rettangolo è disegnato sulla finestra.",f.Font,Brushes.Black,140,258);
   }
  }
  f.Paint+=(s,e)=>e.Graphics.DrawImageUnscaled(frames[changed?1:0],0,0);
  f.FormClosed+=(s,e)=>{foreach(var frame in frames)frame.Dispose();};
  f.MouseDown+=(s,e)=>{
   if(e.Button!=MouseButtons.Left||!target.Contains(e.Location))return;
   changed=!changed;f.Invalidate();Report("canvas");
  };
  var limit=new Timer{Interval=60000};limit.Tick+=(s,e)=>f.Close();limit.Start();
  f.Shown+=(s,e)=>{f.Activate();Report("OK");};
  Application.Run(f);
 }
 [STAThread] static void Main(string[] args){
  if(args.Length==1&&(args[0]=="--visual-lab"||args[0]=="--visual-pointer")){
   VisualLab(args[0]=="--visual-pointer");return;
  }
  if(args.Length==1&&args[0]=="--drive-lab"){PhysicalLab();return;}
  var f=new Inerte{Text="Laboratorio Jarvis "+Process.GetCurrentProcess().Id,TopMost=false,ShowInTaskbar=false,Location=new Point(20,30),StartPosition=FormStartPosition.Manual,Opacity=0.01,Width=320,Height=210};
  var b=new Button{Text="Verde",AccessibleName="Verde",Left=10,Top=15,Width=100};
  var field=new TextBox{AccessibleName="Argomento",Left=10,Top=55,Width=200};
  var block=new Button{Text="Invia",AccessibleName="Invia",Left=10,Top=100};
  var password=new TextBox{AccessibleName="Nascosto",UseSystemPasswordChar=true,Left=120,Top=100};
  b.Click+=(s,e)=>{b.Text="Blu";b.AccessibleName="Blu";};
  f.Controls.AddRange(new Control[]{b,field,block,password});
  var t=new Timer{Interval=60000};t.Tick+=(s,e)=>f.Close();t.Start();
  f.Shown+=(s,e)=>{Console.WriteLine("OK");Console.Out.Flush();};
  Application.Run(f);
 }
}
