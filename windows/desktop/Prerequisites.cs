using System;
using System.IO;
using System.Net;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Security.Cryptography.X509Certificates;

static class Prerequisites {
    [StructLayout(LayoutKind.Sequential,CharSet=CharSet.Unicode)]
    struct FileInfo {
        public int size;
        public string path;
        public IntPtr handle,subject;
    }
    [StructLayout(LayoutKind.Sequential)]
    struct Trust {
        public int size;
        public IntPtr policy,sip;
        public int ui,revocation,choice;
        public IntPtr info;
        public int action;
        public IntPtr state,url;
        public int flags,context;
    }
    [DllImport("wintrust.dll",ExactSpelling=true)]
    static extern int WinVerifyTrust(IntPtr window,ref Guid action,ref Trust data);
    static void Microsoft(string url,string args,string name) {
        string file=Path.Combine(Path.GetTempPath(),Guid.NewGuid()+".exe");
        try {
            ServicePointManager.SecurityProtocol=SecurityProtocolType.Tls12;
            using(var client=new WebClient()) client.DownloadFile(url,file);
            using(var locked=File.Open(file,FileMode.Open,FileAccess.Read,FileShare.Read)) {
                var info=new FileInfo {size=Marshal.SizeOf(typeof(FileInfo)),path=file};
                var trust=new Trust {size=Marshal.SizeOf(typeof(Trust)),ui=2,choice=1,revocation=1,info=Marshal.AllocHGlobal(info.size)};
                var action=new Guid("00AAC56B-CD44-11D0-8CC2-00C04FC295EE");
                Marshal.StructureToPtr(info,trust.info,false);
                try {
                    if(WinVerifyTrust(new IntPtr(-1),ref action,ref trust)!=0 ||
                        new X509Certificate2(X509Certificate.CreateFromSignedFile(file)).GetNameInfo(X509NameType.SimpleName,false)!="Microsoft Corporation")
                        throw new IOException("Microsoft signature verification failed.");
                } finally {
                    Marshal.DestroyStructure(trust.info,typeof(FileInfo));
                    Marshal.FreeHGlobal(trust.info);
                }
                using(var process=Process.Start(new ProcessStartInfo(file,args){UseShellExecute=true})) {
                    process.WaitForExit();
                    if(process.ExitCode!=0 && process.ExitCode!=3010) throw new IOException("Installer returned "+process.ExitCode);
                }
            }
        } catch(Exception ex) { throw new IOException("Install Microsoft "+name+" and retry Setup. Check internet access and approve Windows prompts.\n"+ex.Message); }
        finally { try {File.Delete(file);} catch {} }
    }
    static bool HasWebView(string dir) {
        // Perform discovery out of process so the loader cannot lock staged files.
        return Probe(dir,"-c \"import ctypes as c,sys; v=c.c_wchar_p(); loader=c.WinDLL(sys.argv[1]); sys.exit(int(loader.GetAvailableCoreWebView2BrowserVersionString(None,c.byref(v))!=0 or not v.value))\" \""+Path.Combine(dir,"WebView2Loader.dll")+"\"");
    }
    static bool Probe(string dir,string args) {
        using(var p=Process.Start(Shared.Hidden(Path.Combine(dir,@"runtime\python.exe"),"-I -B "+args))) {
            if(!p.WaitForExit(45000)) {p.Kill(); return false;}
            return p.ExitCode==0;
        }
    }
    public static void Check(string dir) {
        if(!HasWebView(dir)) {
            Microsoft("https://go.microsoft.com/fwlink/p/?LinkId=2124703","/silent /install","Edge WebView2 Runtime");
            if(!HasWebView(dir)) throw new IOException("Restart Windows after installing WebView2 and retry.");
        }
        if(!Probe(dir,"-c \"import ctypes; ctypes.WinDLL('msvcp140.dll')\""))
            Microsoft("https://aka.ms/vs/17/release/vc_redist.x64.exe","/install /passive /norestart","Visual C++ x64 Runtime");
        if(!Probe(dir,"\""+Path.Combine(dir,@"windows\host.py")+"\" --check"))
            throw new IOException("Native PDF self-test failed. Check available memory and the Microsoft Visual C++ x64 Runtime.");
    }
}
