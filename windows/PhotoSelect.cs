using System;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("Keeper")]
[assembly: AssemblyProduct("Keeper")]
[assembly: AssemblyDescription("Windows launcher for Keeper")]
[assembly: AssemblyVersion("1.0.0.0")]

internal static class Keeper
{
    private const string Address = "http://127.0.0.1:8765/";
    private const string Bootstrap =
        "import os,runpy,sys\n" +
        "log,app=sys.argv[1:3]\n" +
        "sys.stdout=sys.stderr=open(log,'a',encoding='utf-8',buffering=1)\n" +
        "sys.argv=[app,'--no-browser']\n" +
        "sys.path.insert(0,os.path.dirname(app))\n" +
        "runpy.run_path(app,run_name='__main__')\n";

    [STAThread]
    private static int Main(string[] args)
    {
        bool checkOnly = args.Length == 1 && args[0] == "--check";
        try
        {
            using (var mutex = new Mutex(false, @"Local\Keeper.Launcher.8765"))
            {
                bool acquired;
                try { acquired = mutex.WaitOne(TimeSpan.FromSeconds(55)); }
                catch (AbandonedMutexException) { acquired = true; }
                if (!acquired) throw new IOException("Keeper 시작을 기다리는 시간이 초과됐습니다.");
                try { EnsureServer(); }
                finally { mutex.ReleaseMutex(); }
            }

            if (!checkOnly) OpenWindow();
            return 0;
        }
        catch (Exception error)
        {
            if (!checkOnly)
                MessageBox.Show(error.Message, "Keeper", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

    private static bool ServerReady()
    {
        try
        {
            var request = (HttpWebRequest)WebRequest.Create(Address);
            request.AllowAutoRedirect = false;
            request.Proxy = null;
            request.Timeout = request.ReadWriteTimeout = 1200;
            using (var response = (HttpWebResponse)request.GetResponse())
            using (var reader = new StreamReader(response.GetResponseStream(), Encoding.UTF8))
                return response.StatusCode == HttpStatusCode.OK &&
                       reader.ReadToEnd().Contains("<meta name=\"app-id\" content=\"photoselect\">");
        }
        catch (WebException) { return false; }
    }

    private static void EnsureServer()
    {
        if (ServerReady()) return;

        string app = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "app.py");
        if (!File.Exists(app)) throw new FileNotFoundException("Keeper 앱 파일을 찾을 수 없습니다.\n" + app);

        string temp = Path.Combine(Path.GetTempPath(), "photoselect");
        string matplotlib = Directory.CreateDirectory(Path.Combine(temp, "matplotlib")).FullName;
        string log = Path.Combine(temp, "Keeper.log");
        string python = Environment.GetEnvironmentVariable("PHOTOSELECT_PYTHON");
        if (String.IsNullOrWhiteSpace(python))
        {
            string local = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, ".venv", "Scripts", "python.exe");
            python = File.Exists(local) ? local : "python.exe";
        }

        var start = new ProcessStartInfo
        {
            FileName = python,
            WorkingDirectory = Path.GetDirectoryName(app),
            Arguments = "-B -c " + Quote(Bootstrap) + " " + Quote(log) + " " + Quote(app),
            CreateNoWindow = true,
            UseShellExecute = false
        };
        start.EnvironmentVariables["MPLCONFIGDIR"] = matplotlib;
        start.EnvironmentVariables["PYTHONUTF8"] = "1";

        using (Process server = Process.Start(start))
        {
            var elapsed = Stopwatch.StartNew();
            do
            {
                if (ServerReady()) return;
                if (server.HasExited) break;
                Thread.Sleep(250);
            } while (elapsed.Elapsed < TimeSpan.FromSeconds(40));
        }

        throw new IOException("Keeper 서버를 시작할 수 없습니다.\n실행 기록: " + log);
    }

    private static void OpenWindow()
    {
        string[] locations = {
            Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86),
            Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData)
        };
        string[] browsers = { @"Microsoft\Edge\Application\msedge.exe", @"Google\Chrome\Application\chrome.exe" };
        foreach (string browser in browsers)
        {
            foreach (string location in locations)
            {
                if (String.IsNullOrEmpty(location)) continue;
                string path = Path.Combine(location, browser);
                if (!File.Exists(path)) continue;
                Process.Start(new ProcessStartInfo(path, "--app=" + Address) { UseShellExecute = true });
                return;
            }
        }

        Process.Start(new ProcessStartInfo(Address) { UseShellExecute = true });
    }

    private static string Quote(string value)
    {
        var quoted = new StringBuilder("\"");
        int backslashes = 0;
        foreach (char character in value)
        {
            if (character == '\\')
            {
                backslashes++;
                continue;
            }
            quoted.Append('\\', character == '"' ? backslashes * 2 + 1 : backslashes);
            quoted.Append(character);
            backslashes = 0;
        }
        return quoted.Append('\\', backslashes * 2).Append('"').ToString();
    }
}
