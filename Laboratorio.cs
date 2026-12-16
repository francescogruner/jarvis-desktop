using System;
using System.Windows.Forms;
using System.Drawing;
using System.IO;
using System.Diagnostics;
class Inerte:Form {protected override bool ShowWithoutActivation {get{return true;}}}
class LabForm {
 [STAThread] static void Main(){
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
