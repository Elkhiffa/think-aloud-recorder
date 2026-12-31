// A transport helper, separate from the original software archive. No installer or configuration changes.
using System;
using System.IO;
using System.Diagnostics;
using System.Drawing;
using System.IO.Compression;
using System.Text;
using System.Reflection;
using System.Security.Cryptography;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

[assembly: AssemblyTitle("Think Aloud 公司试用启动工具")]
[assembly: AssemblyDescription("打开独立的 Think Aloud 0.13.1 公司试用副本")]
[assembly: AssemblyProduct("Think Aloud 公司试用")]
[assembly: AssemblyVersion("0.13.1.0")]
[assembly: AssemblyFileVersion("0.13.1.0")]

internal static class CompanyStart {
    const string ZipName = "ExperienceRecorder-0.13.1-windows-x64-candidate.zip";
    const string ZipSHA = "1BC0E9567CC97C36F603D1123960D245BF8A5BB8DB76BF78454975DBB1B8FAAB";
    const string ExeSHA = "E0BBE325E50CC22611A4D617C6A9F5C48D400198AE223092BE1203293FBB63EC";
    const string SetupSHA = "E0DB05F610F5162D69D686AB7B13EA9775F806160DFCA1C0638E0EF5AFAA1FA2";
    const string Title = "Think Aloud  0.13.1";
    static readonly string Root = Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);
    static readonly string Materials = Path.Combine(Root, "配套文件");
    static readonly string Product = Path.Combine(Root, "程序");
    static readonly string App = Path.Combine(Product, "app");
    static readonly string Launch = Path.Combine(Product, "Think Aloud.exe");
    static readonly string Python = Path.Combine(App, "runtime", "python.exe");
    static readonly string Preparer = Path.Combine(Materials, "启动工具", "prepare.py");
    static readonly string Archive = Path.Combine(Materials, "delivery", ZipName);
    static string Hex(byte[] hash) { return BitConverter.ToString(hash).Replace("-", ""); }
    static string Digest(Stream data) { using (var sha = SHA256.Create()) return Hex(sha.ComputeHash(data)); }
    static bool Matches(string path, string digest) {
        if (!File.Exists(path)) return false;
        using (var f = File.OpenRead(path)) return Digest(f) == digest;
    }
    static bool DirectChild(string folder) {
        return String.Equals(Path.GetDirectoryName(Path.GetFullPath(folder)), Root, StringComparison.OrdinalIgnoreCase);
    }

    static void Unpack(Action<string> update) {
        if (!File.Exists(Archive))
            throw new InvalidDataException("请先在资源管理器中把整个公司压缩包解压到一个新文件夹，再打开启动工具。");
        update("正在核对程序文件");
        using (var file = File.OpenRead(Archive)) {
            if (Digest(file) != ZipSHA)
                throw new InvalidDataException("程序压缩包不完整。请重新复制公司包，解压到新文件夹。");
            file.Position = 0;
            string stage = Path.Combine(Root, "准备程序-" + Guid.NewGuid().ToString("N").Substring(0,8));
            if (!DirectChild(stage) || !DirectChild(Product) || Directory.Exists(stage) || Directory.Exists(Product))
                throw new IOException("准备目录已有内容。请把公司包解压到新的本地文件夹。");
            string prefix = stage + Path.DirectorySeparatorChar;
            using (var zip = new ZipArchive(file, ZipArchiveMode.Read)) {
                Directory.CreateDirectory(stage);
                int count = 0;
                foreach (var item in zip.Entries) {
                    string path = Path.GetFullPath(Path.Combine(stage,item.FullName));
                    if (!path.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
                        throw new InvalidDataException("程序包内的文件路径有误。");
                    Directory.CreateDirectory(Path.GetDirectoryName(path));
                    using (Stream input = item.Open())
                    using (Stream output = new FileStream(path,FileMode.CreateNew,FileAccess.Write,FileShare.None))
                        input.CopyTo(output);
                    if (++count % 125 == 0) update("首次展开程序   " + (100 * count / zip.Entries.Count) + "%");
                }
            }
            if (!Matches(Path.Combine(stage, "Think Aloud.exe"), ExeSHA))
                throw new InvalidDataException("展开后的启动文件校验失败，请检查磁盘空间和公司软件运行权限。");
            Directory.Move(stage, Product); // both direct children, destination must not exist
        }
    }

    static int Prepare(Action<string> update) {
        if (!Directory.Exists(Product)) Unpack(update);
        if (!Matches(Launch,ExeSHA) || !File.Exists(Python))
            throw new InvalidDataException("程序目录与本次试用包不匹配。请保留现有文件，另选新目录完整解压。");
        if (!Matches(Preparer,SetupSHA))
            throw new InvalidDataException("缺少完整的离线准备工具。请确认已解压“配套文件”文件夹。");
        update("正在检查本地转写和文字识别组件");
        var info = new ProcessStartInfo(Python, "-I -B -X utf8 \"" + Preparer + "\"");
        info.UseShellExecute=false; info.CreateNoWindow=true; info.WorkingDirectory=App;
        using (var task = Process.Start(info)) {
            task.WaitForExit();
            return task.ExitCode;
        }
    }

    static int Open(bool diagnostic) {
        var info = new ProcessStartInfo(Launch, diagnostic ? "--self-check" : "");
        info.UseShellExecute=false; info.WorkingDirectory=Product;
        using (var proc = Process.Start(info)) {
            if (!diagnostic) return 0;
            proc.WaitForExit();
            return proc.ExitCode;
        }
    }
    static string Reason(Exception ex) {
        if (ex is InvalidDataException) return ex.Message;
        if (ex is PathTooLongException) return "请把整个试用文件夹放到较短的本地路径，如 D:\\Think Aloud 0.13.1。";
        if (ex is UnauthorizedAccessException) return "无法写入当前目录。请在本机选一个可以写入的文件夹完整解压。";
        return "请确认当前目录可写、空间足够，并且公司允许打开本程序。请保留现有文件。\n\n" + ex.Message;
    }
    static int RunWindow() {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        int exit = 1;
        using (var form = new Form()) {
            form.Text = Title;
            form.Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            form.StartPosition = FormStartPosition.CenterScreen;
            form.FormBorderStyle = FormBorderStyle.FixedDialog;
            form.MaximizeBox = false;
            form.AutoScaleDimensions = new SizeF(96F,96F);
            form.AutoScaleMode = AutoScaleMode.Dpi;
            form.BackColor = Color.FromArgb(250,248,244);
            form.ClientSize = new Size(456,147);
            var headline = new Label { Left=22, Top=18, Width=412, Height=36, Text="正在打开 Think Aloud",
                Font=new Font("Microsoft YaHei UI",12.5f,FontStyle.Bold), ForeColor=Color.FromArgb(42,37,33) };
            var status = new Label { Left=23, Top=60, Width=408, Height=30, Text="请稍候",
                Font=new Font("Microsoft YaHei UI",10f), ForeColor=Color.FromArgb(79,70,60) };
            var bar = new ProgressBar { Left=25,Top=103,Width=405,Height=9,Style=ProgressBarStyle.Marquee };
            form.Controls.AddRange(new Control[]{headline,status,bar});
            bool working = true;
            form.FormClosing += delegate(object sender, FormClosingEventArgs e) {
                if (working && e.CloseReason == CloseReason.UserClosing) {
                    e.Cancel=true; form.WindowState=FormWindowState.Minimized;
                }
            };
            form.Shown += async delegate {
                try {
                    IProgress<string> display = new Progress<string>(msg => status.Text = msg);
                    int result = await Task.Run(() => Prepare(display.Report));
                    if (result != 0) {
                        string part=result==1 ? "本地转写模型" : result==2 ? "文字识别组件" : "离线组件";
                        string msg=part+"还没准备好。请确认“配套文件”完整、目录可写并且空间足够，重开可重新检查。"
                            +"\n\n仍可以录制和回看。现在继续打开 Think Aloud 吗？";
                        if (MessageBox.Show(form,msg,Title,MessageBoxButtons.YesNo,MessageBoxIcon.Warning)!=DialogResult.Yes) return;
                    }
                    exit=Open(false);
                } catch (Exception ex) {
                    MessageBox.Show(form,Reason(ex),Title,MessageBoxButtons.OK,MessageBoxIcon.Warning);
                } finally { working=false;form.Close(); }
            };
            Application.Run(form);
        }
        return exit;
    }

    [STAThread] static int Main(string[] args) {
        bool check = args.Length==1 && args[0]=="--self-check";
        string key;
        using (var sha=SHA256.Create()) key=Hex(sha.ComputeHash(Encoding.UTF8.GetBytes(Root.ToUpperInvariant())));
        bool first;
        using (var instance=new Mutex(true,"Local\\ThinkAloudPortable_"+key,out first)) {
            if (!first) return 0;
            try {
                if (!check) return RunWindow();
                int result=Prepare(delegate(string msg){});
                return result==0 ? Open(true) : 20+result;
            } catch (Exception ex) {
                if (!check) MessageBox.Show(Reason(ex),Title);
                return 11;
            } finally { instance.ReleaseMutex(); }
        }
    }
}
