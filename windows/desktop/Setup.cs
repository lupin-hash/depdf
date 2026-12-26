using System;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Collections.Generic;
using System.Threading;
using System.Threading.Tasks;
using System.Diagnostics;
using System.Drawing;
using System.Windows.Forms;
using Microsoft.Win32;

class Setup : Form {
    static readonly string Key=(Shared.Test==null ? @"Software\Microsoft\Windows\CurrentVersion\Uninstall\" : @"Software\DePDFTests\")+Shared.Id;
    static readonly string Installed=Registry.GetValue(@"HKEY_CURRENT_USER\"+Key,"InstallLocation",null) as string;
    static readonly string[] Places=Shared.Test==null ?
        new[]{Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),Environment.GetFolderPath(Environment.SpecialFolder.Programs)} :
        new[]{Path.Combine(Shared.Test,"Desktop"),Path.Combine(Shared.Test,"Programs")};
    static string DefaultParent() {
        if(Installed!=null) return Path.GetDirectoryName(Installed);
        if(Shared.Test!=null) return Path.Combine(Shared.Test,"Custom Folder");
        string legacy=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),@"DePDF\location.txt");
        if(File.Exists(legacy)) {
            string path=File.ReadAllText(legacy).Trim();
            if(Path.IsPathRooted(path) && Directory.Exists(path)) return path;
        }
        return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"Programs");
    }
    static string Link(string place,string exe,bool remove) {
        Directory.CreateDirectory(place);
        dynamic shell=Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        foreach(var title in new[]{"DePDF","DePDF Desktop","DePDF Desktop (x64)"}) {
            string path=Path.Combine(place,title+".lnk");
            bool exists=File.Exists(path);
            dynamic link=shell.CreateShortcut(path);
            if(exists && !String.Equals((string)link.TargetPath,exe,StringComparison.OrdinalIgnoreCase)) continue;
            if(remove) {
                if(exists) File.Delete(path);
                continue;
            }
            link.TargetPath=exe;
            link.WorkingDirectory=Path.GetDirectoryName(exe);
            link.IconLocation=exe+",0";
            link.Save();
            return path;
        }
        if(!remove) throw new IOException("Existing shortcuts belong to another program.");
        return null;
    }
    static void GuardPath(string root,string file) {
        if(!Path.GetFullPath(file).StartsWith(root+"\\",StringComparison.OrdinalIgnoreCase) ||
           file.EndsWith(".pdf",StringComparison.OrdinalIgnoreCase)) throw new IOException("Invalid application file.");
        for(string p=file;p!=root;p=Path.GetDirectoryName(p)) {
            if(String.IsNullOrEmpty(p) || ((File.Exists(p)||Directory.Exists(p)) && (File.GetAttributes(p)&FileAttributes.ReparsePoint)!=0))
                throw new IOException("Unexpected link in application directory.");
        }
    }
    static void Register(string dir,string version) {
        using(var key=Registry.CurrentUser.CreateSubKey(Key)) {
            key.SetValue("InstallLocation",dir);
            key.SetValue("DisplayName","DePDF");
            key.SetValue("DisplayVersion",version);
            key.SetValue("DisplayIcon",Path.Combine(dir,"DePDF.exe"));
            key.SetValue("UninstallString","\""+Path.Combine(dir,"Remove.exe")+"\" --uninstall");
            key.SetValue("NoModify",1);
            key.SetValue("NoRepair",1);
        }
    }
    static string Install(string parent) {
        string dir=Path.Combine(Path.GetFullPath(parent),"DePDF Desktop");
        string exe=Path.Combine(dir,"DePDF.exe");
        bool upgrade=Installed!=null;
        if(upgrade && !String.Equals(Installed,dir,StringComparison.OrdinalIgnoreCase))
            throw new IOException("Uninstall the previous version before changing folders.");
        string previous=Registry.GetValue(@"HKEY_CURRENT_USER\"+Key,"DisplayVersion","") as string;
        if(upgrade && new Version(previous)>new Version(Shared.Version)) throw new IOException("A newer version is already installed.");
        if(Directory.Exists(dir) && ((File.GetAttributes(dir)&FileAttributes.ReparsePoint)!=0 ||
            (!upgrade && Directory.EnumerateFileSystemEntries(dir).Any())))
            throw new IOException("Choose a folder without an existing DePDF Desktop subfolder.");
        string stage=dir+".stage-"+Guid.NewGuid();
        string backup=stage+".backup";
        var changes=new Stack<Action>();
        bool keep=false;
        try {
            Directory.CreateDirectory(stage);
            using(var stream=typeof(Setup).Assembly.GetManifestResourceStream("payload"))
            using(var zip=new ZipArchive(stream,ZipArchiveMode.Read)) zip.ExtractToDirectory(stage);
            Prerequisites.Check(stage);
            var names=Directory.GetFiles(stage,"*",SearchOption.AllDirectories).Select(p=>p.Substring(stage.Length+1)).ToList();
            File.WriteAllLines(Path.Combine(stage,"installed.txt"),names);
            names.Add("installed.txt");
            var owned=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            string list=Path.Combine(dir,"installed.txt");
            if(upgrade && File.Exists(list)) owned.UnionWith(File.ReadAllLines(list));
            owned.Add("installed.txt");
            foreach(string name in names) {
                string dest=Path.Combine(dir,name), old=Path.Combine(backup,name);
                GuardPath(dir,dest);
                Directory.CreateDirectory(Path.GetDirectoryName(dest));
                if(File.Exists(dest)) {
                    if(!upgrade || !owned.Contains(name)) throw new IOException("Unrelated file at "+dest);
                    Directory.CreateDirectory(Path.GetDirectoryName(old));
                    File.Move(dest,old);
                    changes.Push(()=>File.Move(old,dest));
                }
                File.Move(Path.Combine(stage,name),dest);
                changes.Push(()=>File.Delete(dest));
                if(Shared.Test!=null && name=="WebView2Loader.dll" && File.Exists(Path.Combine(Shared.Test,"fail"))) throw new IOException("Simulated upgrade failure");
            }
            Prerequisites.Check(dir);
            foreach(string place in Places) {
                string shortcut=Link(place,exe,false);
                if(!upgrade) changes.Push(()=>File.Delete(shortcut));
            }
            changes.Push(()=>{if(upgrade) Register(dir,previous); else Registry.CurrentUser.DeleteSubKey(Key,false);});
            Register(dir,Shared.Version);
            return exe;
        } catch {
            while(changes.Count!=0) try {changes.Pop()();} catch {keep=true;}
            if(keep) throw new IOException("Unable to finish rollback. Previous files retained in "+backup);
            throw;
        } finally {
            foreach(string tmp in new[]{stage,backup}) if(!keep && Directory.Exists(tmp)) try {Directory.Delete(tmp,true);} catch {}
        }
    }

    static void Remove(bool data) {
        string dir=Installed;
        if(dir==null || Path.GetFileName(dir)!="DePDF Desktop" || (File.GetAttributes(dir)&FileAttributes.ReparsePoint)!=0)
            throw new IOException("Installation not found.");
        string list=Path.Combine(dir,"installed.txt");
        foreach(string name in File.ReadAllLines(list)) {
            string path=Path.Combine(dir,name);
            GuardPath(dir,path);
            File.Delete(path);
            for(string p=Path.GetDirectoryName(path);p!=dir && Directory.Exists(p) && !Directory.EnumerateFileSystemEntries(p).Any();p=Path.GetDirectoryName(p))
                Directory.Delete(p);
        }
        File.Delete(list);
        if(!Directory.EnumerateFileSystemEntries(dir).Any()) Directory.Delete(dir);
        foreach(string place in Places) Link(place,Path.Combine(dir,"DePDF.exe"),true);
        Registry.CurrentUser.DeleteSubKey(Key,false);
        if(data) {
            string profile=Path.Combine(Shared.Data,"Profile");
            if(Directory.Exists(profile)) {
                for(int i=0;;i++) {
                    try { Directory.Delete(profile,true); break; }
                    catch(IOException) { if(i==15) throw; Thread.Sleep(400); }
                }
            }
        }
    }
    static T Exclusive<T>(Func<T> action,bool wait) {
        using(var mutex=new Mutex(false,Shared.Id)) {
            try {if(!mutex.WaitOne(wait?30000:0)) throw new IOException("Close DePDF and try again.");}
            catch(AbandonedMutexException) {}
            try {return action();} finally {mutex.ReleaseMutex();}
        }
    }
    [STAThread] static int Main(string[] args) {
        Shared.Init();
        try {
            if(args.Contains("--uninstall")) {
                if(Shared.Test==null && MessageBox.Show("Uninstall DePDF? Your exported documents will be kept.","DePDF",MessageBoxButtons.YesNo)!=DialogResult.Yes) return 0;
                if(Installed==null) throw new IOException("No installed copy found.");
                string temp=Path.Combine(Path.GetTempPath(),"DePDF-"+Guid.NewGuid()+".exe");
                File.Copy(Application.ExecutablePath,temp);
                Process.Start(Shared.Hidden(temp,"--remove "+Process.GetCurrentProcess().Id));
                return 0;
            }
            if(args.Contains("--remove")) {
                try {Process.GetProcessById(int.Parse(args[1])).WaitForExit(5000);} catch(ArgumentException) {}
                bool data=Shared.Test!=null || MessageBox.Show("Also delete DePDF's desktop settings and cached unlocked copies?","DePDF",MessageBoxButtons.YesNo)==DialogResult.Yes;
                Exclusive(()=>{Remove(data);return true;},false);
                return 0;
            }
            if(args.Contains("--update") || (Shared.Test!=null && args.Contains("--test"))) {
                if(args.Contains("--update") && Installed==null) return 1;
                Exclusive(()=>Install(DefaultParent()),true);
            } else Application.Run(new Setup());
            return 0;
        } catch(Exception ex) {Shared.Error(ex.Message);return 1;}
    }
    Setup() {
        Text="DePDF Setup";
        Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition=FormStartPosition.CenterScreen;
        FormBorderStyle=FormBorderStyle.FixedDialog;
        MaximizeBox=false;
        BackColor=Color.FromArgb(255,248,244);
        Font=new Font("Segoe UI",10);
        ClientSize=new Size(560,286);
        var heading=new Label {Text=Installed==null?"Install DePDF":"Update DePDF",Font=new Font("Segoe UI",19,FontStyle.Bold),AutoSize=true,Left=24,Top=21};
        var note=new Label {Text="Choose where to create the DePDF Desktop folder.",AutoSize=true,Top=81,Left=28};
        var path=new TextBox {Text=DefaultParent(),Top=117,Left=30,Width=392,ReadOnly=true};
        var browse=new Button {Text="Browse…",Top=113,Left=431,Width=100,Height=34,Enabled=Installed==null};
        var progress=new ProgressBar {Top=177,Left=30,Width=500,Height=6,Style=ProgressBarStyle.Marquee,Visible=false};
        var launch=new CheckBox {Text="Open DePDF after setup",AutoSize=true,Top=220,Left=30,Checked=true};
        var install=new Button {Text=Installed==null?"Install":"Update",Left=392,Top=210,Height=44,Width=140,BackColor=Color.FromArgb(148,56,35),ForeColor=Color.White,FlatStyle=FlatStyle.Flat};
        if(Installed!=null) note.Text="Setup will update DePDF Desktop in the saved folder.";
        Controls.AddRange(new Control[]{heading,note,path,browse,progress,launch,install});
        browse.Click+=delegate {using(var d=new FolderBrowserDialog {Description="Choose the parent folder for DePDF Desktop",SelectedPath=path.Text}) if(d.ShowDialog()==DialogResult.OK) path.Text=d.SelectedPath;};
        FormClosing+=(s,e)=>e.Cancel=progress.Visible;
        install.Click+=async delegate {
            install.Enabled=browse.Enabled=false;
            progress.Visible=true;
            note.Text="Checking Windows components and installing DePDF…";
            string parent=path.Text;
            try {
                string exe=await Task.Run(()=>Exclusive(()=>Install(parent),false));
                progress.Visible=false;
                if(launch.Checked) Process.Start(Shared.Hidden(exe,""));
                else MessageBox.Show("DePDF is ready in your Start menu.","DePDF");
                Close();
            } catch(Exception ex) {
                progress.Visible=false;
                Shared.Error(ex.Message);
                note.Text="Setup could not finish. Check the folder and try again.";
                install.Enabled=true; browse.Enabled=Installed==null;
            }
        };
    }
}
