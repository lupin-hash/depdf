using System;
using System.IO;
using System.Net.Http;
using System.Security.Cryptography;
using System.Text;
using System.Diagnostics;
using System.Windows.Forms;
using System.Threading.Tasks;

static class Updates {
    const string Feed="https://github.com/lupin-hash/depdf/releases/download/windows-desktop/";
    static bool Trusted(string manifest,string key) {
        string[] parts=manifest.Trim().Split(' ');
        Version version;
        if(parts.Length!=3 || !Version.TryParse(parts[0],out version) || version.Revision<0 ||
            version<=new Version(Shared.Version) || parts[1].Length!=64) return false;
        try {

        using(var rsa=new RSACryptoServiceProvider()) {
            rsa.PersistKeyInCsp=false;
            rsa.FromXmlString(key);
            return rsa.KeySize>=3072 &&
                rsa.VerifyData(Encoding.UTF8.GetBytes(parts[0]+" "+parts[1]),"SHA256",Convert.FromBase64String(parts[2]));
        }
        } catch(FormatException) {return false;}
          catch(CryptographicException) {return false;}
    }
    public static bool Verify(string manifest,byte[] bytes,string key) {
        if(!Trusted(manifest,key)) return false;
        using(var sha=SHA256.Create())
            return BitConverter.ToString(sha.ComputeHash(bytes)).Replace("-","")==manifest.Trim().Split(' ')[1];
    }
    public static async void Check(Form window) {
        try {
            string key=Build.UpdateKey;
            if(key.Length==0) return;
            string feed=Feed;
            if(Shared.Test!=null) {
                ushort port;
                if(!ushort.TryParse(Environment.GetEnvironmentVariable("DEPDF_TEST_PORT"),out port) || port<1024) return;
                feed="http://127.0.0.1:"+port+"/";
            }
            System.Net.ServicePointManager.SecurityProtocol=System.Net.SecurityProtocolType.Tls12;
            using(var http=new HttpClient(new HttpClientHandler{UseProxy=Shared.Test==null}) {MaxResponseContentBufferSize=160*1024*1024}) {
                http.DefaultRequestHeaders.UserAgent.ParseAdd("DePDF/"+Shared.Version);
                string manifest=await http.GetStringAsync(feed+"desktop.txt");
                if(!Trusted(manifest,key)) return;
                var bytes=await http.GetByteArrayAsync(feed+"DePDF-Setup.exe");
                if(!await Task.Run(()=>Verify(manifest,bytes,key)) || window.IsDisposed) return;
                string path=Path.Combine(Shared.Data,"Update.exe");
                await Task.Run(()=>File.WriteAllBytes(path,bytes));
                if(window.IsDisposed) return;
                window.Text="DePDF — Update ready. Close to install.";
                window.FormClosed+=delegate {
                    try {
                        using(var file=File.Open(path,FileMode.Open,FileAccess.Read,FileShare.Read))
                        using(var reader=new BinaryReader(file))
                            if(Verify(manifest,reader.ReadBytes((int)file.Length),key))
                                Process.Start(Shared.Hidden(path,"--update"));
                    } catch { Shared.Error("Update could not start. Run Setup to upgrade."); }
                };
            }
        } catch { /* Offline, unsigned and malformed releases leave the installation alone. */ }
    }
}
