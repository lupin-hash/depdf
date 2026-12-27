using System;
using System.IO;
using System.Net.Http;
using System.Linq;
using System.Windows.Forms;
using System.Text;
using System.Text.RegularExpressions;
using Microsoft.Web.WebView2.Core;

sealed partial class App {
    [System.Runtime.InteropServices.DllImport("dwmapi.dll")]
    static extern int DwmSetWindowAttribute(IntPtr hwnd,int attribute,ref int value,int size);
    void SetCaption(string hex) {
        if(!Regex.IsMatch(hex,@"\A[0-9a-fA-F]{6}\z") || SystemInformation.HighContrast) return;
        var color=System.Drawing.ColorTranslator.FromHtml("#"+hex);
        int background=System.Drawing.ColorTranslator.ToWin32(color);
        int dark=(299*color.R+587*color.G+114*color.B)<128000 ? 1 : 0;
        int foreground=dark==1 ? 0xffffff : 0;
        // Older Windows versions may only support immersive dark mode.
        if(DwmSetWindowAttribute(Handle,20,ref dark,4)!=0)
            DwmSetWindowAttribute(Handle,19,ref dark,4);
        DwmSetWindowAttribute(Handle,35,ref background,4);
        DwmSetWindowAttribute(Handle,36,ref foreground,4);
    }
    string Pick() {
        if(Shared.Test!=null) return File.Exists(Path.Combine(Shared.Test,"cancel")) ? null :
            Directory.CreateDirectory(Path.Combine(Shared.Test,"exports")).FullName;
        using(var dialog=new FolderBrowserDialog {Description="Save new PDF copies in this folder"})
            return dialog.ShowDialog(this)==DialogResult.OK ? dialog.SelectedPath : null;
    }
    string SavePdf(string name, Stream body) {
        if(name.IndexOfAny(Path.GetInvalidFileNameChars())>=0 || !name.EndsWith(".pdf",StringComparison.OrdinalIgnoreCase)) throw new IOException();
        string tmp=Path.Combine(folder,Guid.NewGuid()+".part");
        try {
            using(var file=new FileStream(tmp,FileMode.CreateNew,FileAccess.Write,FileShare.None)) {
                body.CopyTo(file);
                if(file.Length==0) throw new IOException();
            }
            string dest=Path.Combine(folder,name);
            for(int i=2;File.Exists(dest);i++) dest=Path.Combine(folder,Path.GetFileNameWithoutExtension(name)+" ("+i+").pdf");
            File.Move(tmp,dest);
            return Path.GetFileName(dest);
        } finally { if(File.Exists(tmp)) File.Delete(tmp); }
    }
    async void Request(object sender, CoreWebView2WebResourceRequestedEventArgs e) {
        var req=e.Request;
        if(req.Method!="POST" && req.Method!="OPTIONS") return;
        var def=e.GetDeferral();
        int code=403;
        byte[] data=new byte[0];
        string headers="Content-Type: text/plain;charset=utf-8";
        try {
            string path=new Uri(req.Uri).AbsolutePath;
            if(req.Headers.GetHeader("Origin")!=AppOrigin || view.CoreWebView2.Source!=AppOrigin+"/index.html") return;
            if(req.Method=="OPTIONS") code=200; else if(path.StartsWith("/desktop/caption/",StringComparison.Ordinal)) {
                SetCaption(path.Substring("/desktop/caption/".Length));
                code=200;
            } else if(path=="/desktop/update") {
                data=Encoding.UTF8.GetBytes(Shared.Test!=null || File.Exists(Path.Combine(root,"installed.txt"))
                    ? await Updates.Check(this) : "Run Setup to enable automatic updates.");
                code=200;
            } else if(Regex.IsMatch(path,@"^/desktop/download/[0-9.]+$")) {
                data=Encoding.UTF8.GetBytes(await Updates.Check(this,path.Substring("/desktop/download/".Length)));
                code=200;
            } else if(path=="/desktop/progress") {
                data=Encoding.UTF8.GetBytes(Updates.Progress??"");
                code=200;
            } else if(path=="/desktop/install" && Updates.Ready && !saving) {
                code=200;
                BeginInvoke(new Action(ExitDesktop));
            } else if(path=="/desktop/version") {
                data=Encoding.UTF8.GetBytes(Shared.Version);
                code=200;
            } else if(path=="/desktop/pick") {
                folder=Pick();
                data=Encoding.UTF8.GetBytes(folder??"");
                code=200;
            } else if(path=="/desktop/save" && folder!=null && !saving) {
                saving=true;
                try {
                    data=Encoding.UTF8.GetBytes(SavePdf(Uri.UnescapeDataString(req.Headers.GetHeader("X-Name")),req.Content));
                    code=200;
                } finally { saving=false; }
            } else if(origin!=null && Regex.IsMatch(path,@"^/api/v1/[a-z]+$")) {
                using(var msg=new HttpRequestMessage(HttpMethod.Post,origin+path)) {
                    msg.Headers.Add("Origin",origin);
                    msg.Headers.Add("X-Launch",token);
                    foreach(var key in new[]{"X-File","X-Session"})
                        if(req.Headers.Contains(key)) msg.Headers.Add(key,req.Headers.GetHeader(key));
                    using(var body=new MemoryStream()) {
                        if(req.Content!=null) req.Content.CopyTo(body);
                        msg.Content=new ByteArrayContent(body.GetBuffer(),0,(int)body.Length);
                        using(var res=await client.SendAsync(msg)) {
                            data=await res.Content.ReadAsByteArrayAsync();
                            headers="Content-Type: "+res.Content.Headers.ContentType;
                            if(res.Headers.Contains("X-Preview")) headers+="\r\nX-Preview: "+res.Headers.GetValues("X-Preview").First();
                            code=(int)res.StatusCode;
                        }
                    }
                }
            }
        } catch(Exception ex) {
            if(Shared.Test!=null) Shared.Error(ex.GetType().Name+" "+ex.Message);
            code=503;
        } finally {
            if(!closing) {
                e.Response=view.CoreWebView2.Environment.CreateWebResourceResponse(new MemoryStream(data),code,code==200?"OK":"Unavailable",headers+"\r\nCache-Control: no-store\r\nAccess-Control-Allow-Origin: https://depdf.invalid\r\nAccess-Control-Allow-Methods: POST\r\nAccess-Control-Allow-Headers: X-Session,X-File,X-Launch,X-Name,Content-Type\r\nAccess-Control-Expose-Headers: X-Preview");
                def.Complete();
            }
        }
    }
}
