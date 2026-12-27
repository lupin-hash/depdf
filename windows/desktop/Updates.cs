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
    static bool Trusted(string manifest,string key,bool requireNewer=true) {
        string[] parts=manifest.Trim().Split(' ');
        Version version;
        if(parts.Length!=3 || !Version.TryParse(parts[0],out version) || version.Revision<0 ||
            (requireNewer && version<=new Version(Shared.Version)) || parts[1].Length!=64 || !System.Text.RegularExpressions.Regex.IsMatch(parts[1],@"\A[A-F0-9]{64}\z")) return false;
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
    static Task<string> current;
    public static bool Ready { get; private set; }
    public static string Progress { get; private set; }
    public static Task<string> Check(Form window,string requestedVersion=null) {
        if(Ready) return Task.FromResult("ready");
        if(current==null || current.IsCompleted) current=Download(window,requestedVersion);
        return current;
    }
    const int Limit=160*1024*1024;
    static void Status(Form window,string message) {
        Progress=message;
        if(!window.IsDisposed && (window.Text=="DePDF" || window.Text.StartsWith("DePDF — Update ")))
            window.Text="DePDF — Update "+message;
    }

    // Keep partial bytes across launches. Only a verified file may become Update.exe.
    static async Task Fetch(Form window,HttpClient http,string url,string partial) {
        long offset=File.Exists(partial) ? new FileInfo(partial).Length : 0;
        if(offset>=Limit) offset=0;
        using(var request=new HttpRequestMessage(HttpMethod.Get,url)) {
            if(offset>0) request.Headers.Range=new System.Net.Http.Headers.RangeHeaderValue(offset,null);
            using(var response=await http.SendAsync(request,HttpCompletionOption.ResponseHeadersRead)) {
                if((int)response.StatusCode==416) {
                    File.Delete(partial);
                    throw new IOException();
                }
                response.EnsureSuccessStatusCode();
                long? total=response.Content.Headers.ContentLength;
                if((int)response.StatusCode==206) {
                    var range=response.Content.Headers.ContentRange;
                    if(range==null || range.From!=offset || !range.Length.HasValue) throw new IOException();
                    total=range.Length;
                } else offset=0; // Server ignored Range. Start a fresh file.
                if(total>Limit) throw new InvalidDataException();
                using(var stream=await response.Content.ReadAsStreamAsync())
                using(var file=new FileStream(partial,offset==0?FileMode.Create:FileMode.Append,FileAccess.Write,FileShare.Read,65536,true))
                using(var idle=new System.Threading.Timer(_=>response.Dispose(),null,-1,-1)) {
                    byte[] buffer=new byte[65536];
                    long last=-1;
                    for(;;) {
                        // Limit stalls, not total download time.
                        idle.Change(60000,-1);
                        int count=await stream.ReadAsync(buffer,0,buffer.Length);
                        idle.Change(-1,-1);
                        if(count==0) break;
                        if(file.Position+count>Limit) throw new InvalidDataException();
                        await file.WriteAsync(buffer,0,count);
                        long value=total>0 ? file.Position*100/total.Value : file.Position/1048576;
                        if(value!=last) {
                            Status(window,"downloading "+value+(total>0 ? "%" : " MB"));
                            last=value;
                        }
                    }
                    if(total.HasValue && file.Position!=total.Value) throw new IOException();
                }
            }
        }
    }
    static async Task<bool> ValidFile(string path,string manifest,string key) {
        return await Task.Run(()=>File.Exists(path) && new FileInfo(path).Length<=Limit &&
            Verify(manifest,File.ReadAllBytes(path),key));
    }
    static async Task<string> Download(Form window,string requestedVersion) {
        bool downloading=false;
        try {
            string key=Build.UpdateKey;
            if(key.Length==0) return "Updates unavailable.";
            string feed=Feed;
            if(Shared.Test!=null) {
                ushort port;
                if(!ushort.TryParse(Environment.GetEnvironmentVariable("DEPDF_TEST_PORT"),out port) || port<1024) return "Test feed unavailable.";
                feed="http://127.0.0.1:"+port+"/";
            }
            System.Net.ServicePointManager.SecurityProtocol=System.Net.SecurityProtocolType.Tls12;
            using(var http=new HttpClient(new HttpClientHandler{UseProxy=Shared.Test==null}) {MaxResponseContentBufferSize=160*1024*1024}) {
                http.DefaultRequestHeaders.UserAgent.ParseAdd("DePDF/"+Shared.Version);
                string manifest=await http.GetStringAsync(feed+"desktop.txt");
                if(!Trusted(manifest,key,false)) return "Could not verify the update information.";
                if(new Version(manifest.Trim().Split(' ')[0])<=new Version(Shared.Version))
                    return "DePDF is up to date.";
                string version=manifest.Trim().Split(' ')[0];
                // Never download a different release from the one the user accepted.
                if(requestedVersion!=version) return "available "+version;
                Progress="Starting download…";
                downloading=true;
                string path=Path.Combine(Shared.Data,"Update.exe");
                string digest=manifest.Trim().Split(' ')[1];
                string partial=Path.Combine(Shared.Data,"Update-"+digest+".part");
                if(!await ValidFile(path,manifest,key)) {
                    if(!await ValidFile(partial,manifest,key)) {
                        for(int attempt=0;attempt<3;attempt++) {
                            try {
                                await Fetch(window,http,feed+"DePDF-Setup.exe",partial);
                                break;
                            } catch(Exception) {
                                if(attempt==2 || window.IsDisposed) throw;
                                Status(window,"interrupted. Retrying…");
                            }
                            await Task.Delay(2000*(attempt+1));
                        }
                        if(!await ValidFile(partial,manifest,key)) {
                            File.Delete(partial);
                            Status(window,"could not be verified. Retry in settings.");
                            return "Could not verify the installer.";
                        }
                    }
                    if(File.Exists(path)) File.Replace(partial,path,null);
                    else File.Move(partial,path);
                }
                if(window.IsDisposed) return "";
                Status(window,"ready. Exit to install.");
                window.FormClosed+=delegate {
                    try {
                        using(var file=File.Open(path,FileMode.Open,FileAccess.Read,FileShare.Read))
                        using(var reader=new BinaryReader(file))
                            if(Verify(manifest,reader.ReadBytes((int)file.Length),key))
                                Process.Start(Shared.Hidden(path,"--update"));
                    } catch { Shared.Error("Update could not start. Run Setup to upgrade."); }
                };
            }
            Ready=true;
            return "ready";
        } catch {
            if(downloading) Status(window,"paused. Retry in settings or reopen DePDF.");
            return "Could not finish the update. Check your connection and free space, then retry.";
        }
    }
}
