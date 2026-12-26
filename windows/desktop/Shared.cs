using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Windows.Forms;
using System.Diagnostics;
static class Shared {
    public static string Test = Environment.GetEnvironmentVariable("DEPDF_TEST_HOME");
    public static string Data = Path.Combine(Test ?? Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "DePDF.Desktop");
    public static string Id = Test == null ? "DePDF.Desktop" : "DePDF.Test." + new DirectoryInfo(Test).Name;
    public static string Version = typeof(Shared).Assembly.GetName().Version.ToString();
    [DllImport("user32")] static extern bool SetProcessDpiAwarenessContext(IntPtr mode);
    public static void Init() {
        SetProcessDpiAwarenessContext(new IntPtr(-4));
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
    }
    public static ProcessStartInfo Hidden(string file, string args) {
        return new ProcessStartInfo(file,args) {UseShellExecute=false, CreateNoWindow=true, WorkingDirectory=Path.GetDirectoryName(file)};
    }
    public static void Error(string text) {
        if (Test != null) File.AppendAllText(Path.Combine(Test,"errors.txt"),text+Environment.NewLine);
        else MessageBox.Show(text,"DePDF",MessageBoxButtons.OK,MessageBoxIcon.Error);
    }
}
