using System;
using System.IO;
using System.Net.Http;
using System.Linq;
using System.Drawing;
using System.Diagnostics;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.RegularExpressions;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

sealed partial class App : Form {
    const string AppOrigin = "https://depdf.invalid";
    readonly string root = AppDomain.CurrentDomain.BaseDirectory;
    readonly WebView2 view = new WebView2 {Dock=DockStyle.Fill};
    readonly HttpClient client = new HttpClient(new HttpClientHandler {UseProxy=false,AllowAutoRedirect=false}) {Timeout=Timeout.InfiniteTimeSpan};
    Process host;
    IntPtr job;
    string origin, token, folder;
    bool closing, saving;
    [DllImport("kernel32")] static extern IntPtr CreateJobObject(IntPtr attributes,string name);
    [DllImport("kernel32")] static extern bool SetInformationJobObject(IntPtr handle,int type,byte[] data,int size);
    [DllImport("kernel32")] static extern bool AssignProcessToJobObject(IntPtr handle,IntPtr process);
    [DllImport("kernel32")] static extern bool CloseHandle(IntPtr handle);
    [DllImport("shell32")] static extern int SetCurrentProcessExplicitAppUserModelID([MarshalAs(UnmanagedType.LPWStr)] string id);
    readonly NotifyIcon tray=new NotifyIcon();
    readonly ContextMenuStrip trayMenu=new ContextMenuStrip();
    readonly EventWaitHandle restore=new EventWaitHandle(false,EventResetMode.AutoReset,Shared.Id+".Show");
    RegisteredWaitHandle listener;
    bool exiting, explained;
    void RestoreWindow() {
        if(closing) return;
        Show();
        if(WindowState==FormWindowState.Minimized) WindowState=FormWindowState.Normal;
        Activate();
        view.Focus();
    }
    void ExitDesktop() {
        exiting=true;
        Close();
        exiting=false;
    }
    void SetupTray() {
        tray.Icon=Icon;
        tray.Text="DePDF";
        trayMenu.Items.Add("Open DePDF",null,(s,e)=>RestoreWindow());
        trayMenu.Items.Add("Exit DePDF",null,(s,e)=>ExitDesktop());
        trayMenu.Opening+=(s,e)=>trayMenu.Items[1].Text=Updates.Ready ? "Exit and install update" : "Exit DePDF";
        tray.ContextMenuStrip=trayMenu;
        tray.MouseClick+=(s,e)=>{if(e.Button==MouseButtons.Left) RestoreWindow();};
        tray.Visible=true;
        listener=ThreadPool.RegisterWaitForSingleObject(restore,(state,timeout)=>{
            try { BeginInvoke(new Action(RestoreWindow)); }
            catch(InvalidOperationException) { /* Window already closed. */ }
        },null,Timeout.Infinite,false);
    }
    protected override void OnFormClosed(FormClosedEventArgs e) {
        if(listener!=null) listener.Unregister(null);
        restore.Dispose();
        tray.Visible=false;
        tray.Dispose();
        trayMenu.Dispose();
        base.OnFormClosed(e);
    }

    [STAThread] static void Main() {
        Shared.Init();
        SetCurrentProcessExplicitAppUserModelID(Shared.Id);
        bool first;
        using(var gate=new Mutex(true,Shared.Id,out first)) {
            if (!first) {
                using(var signal=new EventWaitHandle(false,EventResetMode.AutoReset,Shared.Id+".Show"))
                    signal.Set();
                return;
            }
            try { using(var app=new App()) Application.Run(app); }
            catch(Exception ex) { Shared.Error(ex.Message); }
        }
    }
    App() {
        System.Net.ServicePointManager.Expect100Continue=false;
        Text="DePDF";
        Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition=FormStartPosition.CenterScreen;
        MinimumSize=new Size(420,480);
        Size=new Size(Math.Min(1200,Screen.PrimaryScreen.WorkingArea.Width),Math.Min(880,Screen.PrimaryScreen.WorkingArea.Height));
        Controls.Add(view);
        Shown+=Start;
    }
    async Task Launch() {
        job=CreateJobObject(IntPtr.Zero,null);
        // JOBOBJECT_EXTENDED_LIMIT_INFORMATION on x64. LimitFlags = KILL_ON_JOB_CLOSE.
        var limits=new byte[144];
        limits[17]=0x20;
        if(job==IntPtr.Zero || !SetInformationJobObject(job,9,limits,limits.Length)) throw new IOException();
        var start=Shared.Hidden(Path.Combine(root,@"runtime\python.exe"),"-I -B \""+Path.Combine(root,@"windows\host.py")+"\" --desktop --no-browser --port 0");
        start.RedirectStandardInput=start.RedirectStandardOutput=start.RedirectStandardError=true;
        if(Shared.Test!=null) start.EnvironmentVariables["LOCALAPPDATA"]=Shared.Test;
        host=Process.Start(start);
        host.BeginErrorReadLine();
        if(!AssignProcessToJobObject(job,host.Handle)) throw new IOException();
        byte[] bytes=new byte[32];
        using(var rng=RandomNumberGenerator.Create()) rng.GetBytes(bytes);
        token=BitConverter.ToString(bytes).Replace("-","").ToLowerInvariant();
        host.StandardInput.WriteLine(token);
        var ready=host.StandardOutput.ReadLineAsync();
        if(await Task.WhenAny(ready,Task.Delay(20000))!=ready) throw new TimeoutException();
        string url=await ready;
        if(url==null || !Regex.IsMatch(url,@"^http://127\.0\.0\.1:[1-9]\d{0,4}$") || new Uri(url).Port<1024) throw new IOException();
        origin=url;
        if(Shared.Test!=null) File.WriteAllText(Path.Combine(Shared.Test,"port"),new Uri(url).Port.ToString());
        host.SynchronizingObject=this;
        host.Exited+=delegate {
            if(!closing && origin!=null) {
                origin=null;
                Text="DePDF — Engine stopped. Reload with Ctrl+R for offline mode or restart DePDF.";
                if(job!=IntPtr.Zero) { CloseHandle(job); job=IntPtr.Zero; }
            }
        };
        host.EnableRaisingEvents=true;
    }
    async void Start(object sender, EventArgs args) {
        try {
            if(!Environment.GetCommandLineArgs().Contains("--fallback")) {
                try { await Launch(); }
                catch { Stop(); Text="DePDF — Offline mode. Run Setup to repair the native engine."; }
            }
            if(closing) return;
            var env=await CoreWebView2Environment.CreateAsync(null,Path.Combine(Shared.Data,"Profile"));
            if(closing) return;
            await view.EnsureCoreWebView2Async(env);
            if(closing) return;
            var web=view.CoreWebView2;
            web.Settings.AreDevToolsEnabled=false;
            web.Settings.AreHostObjectsAllowed=false;
            web.Settings.IsWebMessageEnabled=false;
            web.Settings.AreDefaultContextMenusEnabled=false;
            web.Settings.IsPasswordAutosaveEnabled=false;
            web.Settings.IsGeneralAutofillEnabled=false;
            web.NavigationStarting+=(s,e)=>e.Cancel=e.Uri!=AppOrigin+"/index.html";
            web.FrameNavigationStarting+=(s,e)=>e.Cancel=true;
            web.NewWindowRequested+=(s,e)=>e.Handled=true;
            web.PermissionRequested+=(s,e)=>e.State=CoreWebView2PermissionState.Deny;
            web.DownloadStarting+=(s,e)=>e.Cancel=true;
            web.ProcessFailed+=(s,e)=>{ if(!closing && (e.ProcessFailedKind==CoreWebView2ProcessFailedKind.RenderProcessExited || e.ProcessFailedKind==CoreWebView2ProcessFailedKind.BrowserProcessExited)) {
                Shared.Error("The viewer stopped. Restart DePDF and reopen your original."); ExitDesktop();
            }};
            web.SetVirtualHostNameToFolderMapping("depdf.invalid",Path.Combine(root,"www"),CoreWebView2HostResourceAccessKind.Deny);
            web.AddWebResourceRequestedFilter("https://api.depdf.invalid/*",CoreWebView2WebResourceContext.All,CoreWebView2WebResourceRequestSourceKinds.Document);
            web.WebResourceRequested+=Request;
            await web.AddScriptToExecuteOnDocumentCreatedAsync(File.ReadAllText(Path.Combine(root,@"windows\bridge.js")));
            if(!closing) { SetupTray(); web.Navigate(AppOrigin+"/index.html"); }

        } catch(Exception ex) {
            if(!closing) { Shared.Error("Unable to open DePDF. Repair Microsoft Edge WebView2 or rerun Setup.\n"+ex.Message); ExitDesktop(); }
        }
    }
    void Stop() {
        origin=null;
        if(host!=null) {
            try {host.StandardInput.Close(); if(!host.WaitForExit(4000)) host.Kill();} catch {}
            host.Dispose(); host=null;
        }
        if(job!=IntPtr.Zero) { CloseHandle(job); job=IntPtr.Zero; }
    }
    protected override void OnFormClosing(FormClosingEventArgs e) {
        if(e.CloseReason==CloseReason.UserClosing && !exiting && tray.Visible &&
           !(Shared.Test!=null && File.Exists(Path.Combine(Shared.Test,"exit-test")))) {
            e.Cancel=true;
            Hide();
            if(!explained) {
                explained=true;
                tray.ShowBalloonTip(4000,"DePDF is still running",
                    "PDF jobs continue in the background. Click the tray icon to reopen or right-click to exit.",ToolTipIcon.Info);
            }
            return;
        }
        if(saving) { e.Cancel=true; Text="DePDF — Finishing export. Close again when complete."; return; }
        closing=true;
        client.Dispose();
        Stop();
        base.OnFormClosing(e);
    }
}
