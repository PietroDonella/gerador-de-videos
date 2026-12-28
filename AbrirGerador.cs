using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Threading;
using System.Windows.Forms;

internal static class Program
{
    private const string PythonVersion = "3.12.10";
    private const string PythonEmbedUrl =
        "https://www.python.org/ftp/python/" + PythonVersion + "/python-" + PythonVersion + "-embed-amd64.zip";
    private const string GetPipUrl = "https://bootstrap.pypa.io/get-pip.py";

    [STAThread]
    private static void Main()
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12;

        string root = AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar);
        try
        {
            string python = FindPython(root);
            if (python == null)
            {
                python = PreparePython(root);
            }
            StartLauncher(python, root);
        }
        catch (Exception ex)
        {
            MessageBox.Show(
                "Não foi possível abrir o aplicativo.\n\n" + ex.Message,
                "Gerador de vídeos",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
        }
    }

    private static string FindPython(string root)
    {
        string[] local =
        {
            Path.Combine(root, ".venv", "Scripts", "pythonw.exe"),
            Path.Combine(root, ".venv", "Scripts", "python.exe"),
            Path.Combine(root, "runtime", "python", "pythonw.exe"),
            Path.Combine(root, "runtime", "python", "python.exe"),
        };
        foreach (string candidate in local)
        {
            if (File.Exists(candidate) && PythonWorks(candidate))
            {
                return PreferWindowless(candidate);
            }
        }

        string fromPy = Capture("py", "-3 -c \"import sys; print(sys.executable)\"");
        if (!string.IsNullOrEmpty(fromPy) && File.Exists(fromPy) && PythonWorks(fromPy))
        {
            return PreferWindowless(fromPy);
        }

        foreach (string name in new[] { "pythonw", "python" })
        {
            string found = Capture("where", name);
            if (string.IsNullOrEmpty(found))
            {
                continue;
            }
            string first = found.Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries)[0].Trim();
            if (File.Exists(first) && first.IndexOf("WindowsApps", StringComparison.OrdinalIgnoreCase) < 0 && PythonWorks(first))
            {
                return PreferWindowless(first);
            }
        }
        return null;
    }

    private static string PreferWindowless(string exe)
    {
        string dir = Path.GetDirectoryName(exe);
        string windowless = Path.Combine(dir ?? "", "pythonw.exe");
        return File.Exists(windowless) ? windowless : exe;
    }

    private static bool PythonWorks(string exe)
    {
        try
        {
            string output = Capture(exe, "-c \"import sys; print(sys.executable)\"");
            return !string.IsNullOrEmpty(output);
        }
        catch
        {
            return false;
        }
    }

    private static string PreparePython(string root)
    {
        string python = null;
        Exception error = null;
        using (Form form = BuildForm("Baixando o Python necessário…"))
        {
            Label label = (Label)form.Controls[0];
            Thread worker = new Thread(() =>
            {
                try
                {
                    python = DownloadPython(root, text =>
                    {
                        form.BeginInvoke(new Action(() => label.Text = text));
                    });
                }
                catch (Exception ex)
                {
                    error = ex;
                }
                finally
                {
                    form.BeginInvoke(new Action(form.Close));
                }
            });
            worker.IsBackground = true;
            worker.Start();
            Application.Run(form);
        }
        if (error != null)
        {
            throw error;
        }
        if (string.IsNullOrEmpty(python))
        {
            throw new InvalidOperationException("O Python não pôde ser preparado.");
        }
        return python;
    }

    private static Form BuildForm(string text)
    {
        Form form = new Form();
        form.Text = "Gerador de vídeos";
        form.Width = 420;
        form.Height = 140;
        form.FormBorderStyle = FormBorderStyle.FixedDialog;
        form.MaximizeBox = false;
        form.StartPosition = FormStartPosition.CenterScreen;
        Label label = new Label();
        label.Text = text;
        label.Dock = DockStyle.Fill;
        label.TextAlign = ContentAlignment.MiddleCenter;
        form.Controls.Add(label);
        return form;
    }

    private static string DownloadPython(string root, Action<string> status)
    {
        string runtime = Path.Combine(root, "runtime");
        string target = Path.Combine(runtime, "python");
        string zipPath = Path.Combine(runtime, "python-embed.zip");
        Directory.CreateDirectory(runtime);
        status("Baixando o Python necessário…");
        Download(PythonEmbedUrl, zipPath);
        if (Directory.Exists(target))
        {
            Directory.Delete(target, true);
        }
        Directory.CreateDirectory(target);
        ZipFile.ExtractToDirectory(zipPath, target);
        File.Delete(zipPath);

        string[] pthFiles = Directory.GetFiles(target, "python*._pth");
        if (pthFiles.Length == 0)
        {
            throw new InvalidOperationException("O Python baixado veio incompleto.");
        }
        string pth = File.ReadAllText(pthFiles[0]).Replace("#import site", "import site");
        if (pth.IndexOf("import site", StringComparison.Ordinal) < 0)
        {
            pth += Environment.NewLine + "import site" + Environment.NewLine;
        }
        File.WriteAllText(pthFiles[0], pth);

        string python = Path.Combine(target, "python.exe");
        string getPip = Path.Combine(runtime, "get-pip.py");
        status("Preparando o instalador…");
        Download(GetPipUrl, getPip);
        RunChecked(python, "\"" + getPip + "\"", root);
        File.Delete(getPip);
        return PreferWindowless(python);
    }

    private static void Download(string url, string dest)
    {
        string tmp = dest + ".part";
        using (WebClient client = new WebClient())
        {
            client.DownloadFile(url, tmp);
        }
        if (File.Exists(dest))
        {
            File.Delete(dest);
        }
        File.Move(tmp, dest);
    }

    private static void StartLauncher(string python, string root)
    {
        string launcher = Path.Combine(root, "launcher.py");
        if (!File.Exists(launcher))
        {
            throw new FileNotFoundException("Não encontrei o arquivo launcher.py nesta pasta.");
        }
        ProcessStartInfo info = new ProcessStartInfo();
        info.FileName = python;
        info.Arguments = "\"" + launcher + "\"";
        info.WorkingDirectory = root;
        info.UseShellExecute = false;
        info.CreateNoWindow = true;
        Process.Start(info);
    }

    private static void RunChecked(string file, string args, string cwd)
    {
        ProcessStartInfo info = new ProcessStartInfo();
        info.FileName = file;
        info.Arguments = args;
        info.WorkingDirectory = cwd;
        info.UseShellExecute = false;
        info.CreateNoWindow = true;
        info.RedirectStandardError = true;
        info.RedirectStandardOutput = true;
        using (Process process = Process.Start(info))
        {
            string stderr = process.StandardError.ReadToEnd();
            process.WaitForExit();
            if (process.ExitCode != 0)
            {
                throw new InvalidOperationException(string.IsNullOrWhiteSpace(stderr) ? "Falha ao preparar o Python." : stderr.Trim());
            }
        }
    }

    private static string Capture(string file, string args)
    {
        try
        {
            ProcessStartInfo info = new ProcessStartInfo();
            info.FileName = file;
            info.Arguments = args;
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            info.RedirectStandardOutput = true;
            info.RedirectStandardError = true;
            using (Process process = Process.Start(info))
            {
                string output = process.StandardOutput.ReadToEnd();
                process.WaitForExit(20000);
                if (!process.HasExited || process.ExitCode != 0)
                {
                    return null;
                }
                return output.Trim();
            }
        }
        catch
        {
            return null;
        }
    }
}
