// Indicatore passivo per il controllo scelto. Nessuno spostamento o clic del mouse.
using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;

sealed class IndicatorePC : Form {
    [DllImport("user32.dll")] static extern IntPtr WindowFromPoint(Point p);
    [DllImport("user32.dll")] static extern IntPtr GetAncestor(IntPtr h,int flags);
    [DllImport("user32.dll")] static extern bool SetProcessDpiAwarenessContext(IntPtr context);
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr hwnd);

    protected override bool ShowWithoutActivation {get{return true;}}
    protected override CreateParams CreateParams {
        get {
            var p=base.CreateParams;
            // NOACTIVATE | LAYERED | TRANSPARENT | TOOLWINDOW
            p.ExStyle |= 0x080800A0;
            return p;
        }
    }

    readonly Stopwatch clock=Stopwatch.StartNew();
    readonly System.Windows.Forms.Timer frames=new System.Windows.Forms.Timer{Interval=16};
    readonly Font label=new Font("Segoe UI",9,FontStyle.Bold);
    readonly Color aqua=Color.FromArgb(58,241,199);
    readonly Color teal=Color.FromArgb(0,89,102);
    string next;
    volatile bool end;
    long start;
    IntPtr target;
    Point goal,origin,pos;
    bool ack;
    const int travel=320;

    IndicatorePC(){
        Text="Jarvis · Anteprima"; ShowInTaskbar=false; TopMost=true;
        FormBorderStyle=FormBorderStyle.None; DoubleBuffered=true;
        BackColor=TransparencyKey=Color.Fuchsia;
        StartPosition=FormStartPosition.Manual; ClientSize=new Size(132,94);
        var input=new Thread(delegate(){
            try {
                string line;
                while((line=Console.ReadLine())!=null)Interlocked.Exchange(ref next,line);
            } finally {end=true;}
        });
        input.IsBackground=true; input.Start();
        frames.Tick+=(s,e)=>Frame(); frames.Start();
    }

    void Answer(bool seen){
        if(!ack)return;
        ack=false;
        try {Console.WriteLine(seen?"shown":"hidden"); Console.Out.Flush();}
        catch {end=true;}
    }
    void Cancel(){
        Answer(false);
        if(Visible)Hide();
        target=IntPtr.Zero;
    }
    bool Own(Point p){
        IntPtr top=GetAncestor(WindowFromPoint(p),2);
        return top==target || (Visible && top==Handle);
    }
    void Frame(){
        if(end){frames.Stop();Cancel();Close();Application.ExitThread();return;}
        string line=Interlocked.Exchange(ref next,null);
        long now=clock.ElapsedMilliseconds;
        if(line!=null){
            string[] fields=line.Split(' ');
            int x,y; long win;
            ack=true;
            if(fields.Length!=3||!int.TryParse(fields[0],out x)||!int.TryParse(fields[1],out y)
                ||!long.TryParse(fields[2],out win)||win<=0){Cancel();return;}
            var owner=new IntPtr(win);
            goal=new Point(x,y);
            origin=(Visible && target==owner && pos!=goal)?pos:new Point(x-45,y+35);
            target=owner; start=now;
        }
        if(target==IntPtr.Zero)return;
        long age=now-start;
        if(age>travel+1200||!IsWindowVisible(target)||IsIconic(target)||!Own(goal)){Cancel();return;}
        double u=Math.Min(1.0,age/(double)travel),smooth=u*u*(3-2*u);
        pos=new Point((int)Math.Round(origin.X+(goal.X-origin.X)*smooth),
                      (int)Math.Round(origin.Y+(goal.Y-origin.Y)*smooth-12*Math.Sin(Math.PI*u)));
        if(!Own(pos)){if(Visible)Hide();return;}
        Location=new Point(pos.X-31,pos.Y-31);
        if(!Visible)Show();
        Invalidate();
        if(age>=travel && ack){Update();Answer(Visible && Own(goal));}
    }
    protected override void OnPaint(PaintEventArgs e){
        Graphics g=e.Graphics;
        g.SmoothingMode=SmoothingMode.AntiAlias;g.TranslateTransform(31,31);
        float age=(clock.ElapsedMilliseconds-start-travel)/520f;
        if(age>0 && age<1){
            float r=5+age*22;
            using(var ring=new Pen(aqua,4-3*age))g.DrawEllipse(ring,-r,-r,r*2,r*2);
        }
        Point[] path={new Point(0,0),new Point(7,28),new Point(14,15),new Point(28,10)};
        using(var fill=new SolidBrush(teal))using(var border=new Pen(Color.White,2.2f)){
            border.LineJoin=LineJoin.Round;
            g.FillPolygon(fill,path); g.DrawPolygon(border,path);
            g.FillEllipse(fill,15,19,23,23);g.FillRectangle(fill,26,19,48,23);g.FillEllipse(fill,62,19,23,23);
            g.DrawString("Jarvis",label,Brushes.White,29,21);
        }
    }
    [STAThread] static void Main(){
        try{if(!SetProcessDpiAwarenessContext(new IntPtr(-4)))SetProcessDPIAware();}
        catch(EntryPointNotFoundException){SetProcessDPIAware();}
        Application.EnableVisualStyles();
        using(var form=new IndicatorePC()){Application.Run();}
    }
}
