using System;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

[assembly: AssemblyTitle("HPC Workbench")]
[assembly: AssemblyProduct("HPC Workbench")]

static class HpcWorkbenchWindow
{
    const string GithubRepoUrl = "https://github.com/qiransy/hpc-workbench";

    static void TryOpenGithubRepo(string uri, bool userInitiated)
    {
        if (!userInitiated || (uri != GithubRepoUrl && uri != GithubRepoUrl + "/"))
            return;
        try
        {
            Process.Start(new ProcessStartInfo(GithubRepoUrl) { UseShellExecute = true });
        }
        catch (Win32Exception) { }
        catch (InvalidOperationException) { }
    }
    [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
    static extern int SetCurrentProcessExplicitAppUserModelID(string appId);

    [DllImport("user32.dll")]
    static extern bool SetProcessDpiAwarenessContext(IntPtr context);
    [DllImport("user32.dll")]
    static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")]
    static extern IntPtr MonitorFromPoint(Point point, int flags);
    [DllImport("shcore.dll")]
    static extern int GetDpiForMonitor(IntPtr monitor, int type, out uint x, out uint y);

    sealed class WorkbenchForm : Form
    {
        readonly string settings;

        static int MonitorDpi(Rectangle area)
        {
            uint x, y;
            if (GetDpiForMonitor(MonitorFromPoint(area.Location, 2), 0, out x, out y) == 0 && x > 0)
                return (int)x;
            return 96;
        }

        static int Clamp(int n, int min, int max)
        {
            return Math.Max(min, Math.Min(n, max));
        }

        // Positions are virtual desktop pixels. Sizes are logical at 96 DPI.
        void Fit(Rectangle area, int dpi, int x, int y, int width, int height, bool center)
        {
            MinimumSize = new Size(Math.Min(area.Width, 760 * dpi / 96), Math.Min(area.Height, 520 * dpi / 96));
            int w = Clamp(width, MinimumSize.Width, area.Width);
            int h = Clamp(height, MinimumSize.Height, area.Height);
            Bounds = new Rectangle(center ? area.X + (area.Width - w) / 2 : Clamp(x, area.Left, area.Right - w),
                                   center ? area.Y + (area.Height - h) / 2 : Clamp(y, area.Top, area.Bottom - h), w, h);
        }

        public WorkbenchForm(bool simulation)
        {
            AutoScaleMode = AutoScaleMode.None;
            StartPosition = FormStartPosition.Manual;
            if (!simulation)
                settings = Path.Combine(Environment.GetEnvironmentVariable("LOCALAPPDATA"), "HPCWorkbench", "window.txt");
            var area = Screen.PrimaryScreen.WorkingArea;
            int[] pos = null;
            try
            {
                if (settings != null && File.Exists(settings) && new FileInfo(settings).Length <= 128)
                {
                    var v = Array.ConvertAll(File.ReadAllText(settings).Trim().Split(','), int.Parse);
                    if (v.Length == 5 && Math.Abs((long)v[0]) < 100000 && Math.Abs((long)v[1]) < 100000 &&
                        v[2] > 0 && v[2] <= 32768 && v[3] > 0 && v[3] <= 32768)
                    {
                        pos = v;
                        area = Screen.FromPoint(new Point(v[0], v[1])).WorkingArea;
                    }
                }
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
            catch (FormatException) { }
            catch (OverflowException) { }
            int dpi = MonitorDpi(area);
            if (pos == null)
                Fit(area, dpi, 0, 0, 1180 * dpi / 96, 800 * dpi / 96, true);
            else
            {
                Fit(area, dpi, pos[0], pos[1], pos[2] * dpi / 96, pos[3] * dpi / 96, false);
                if (pos[4] == 1) WindowState = FormWindowState.Maximized;
            }
        }

        protected override void WndProc(ref Message msg)
        {
            if (msg.Msg == 0x02E0 && msg.LParam != IntPtr.Zero) // WM_DPICHANGED
            {
                int[] rect = new int[4];
                Marshal.Copy(msg.LParam, rect, 0, 4);
                var bounds = Rectangle.FromLTRB(rect[0], rect[1], rect[2], rect[3]);
                Fit(Screen.FromRectangle(bounds).WorkingArea, msg.WParam.ToInt32() & 0xffff,
                    bounds.X, bounds.Y, bounds.Width, bounds.Height, false);
                return;
            }
            base.WndProc(ref msg);
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            base.OnFormClosing(e);
            if (e.Cancel || settings == null) return;
            var b = WindowState == FormWindowState.Normal ? Bounds : RestoreBounds;
            if (b.Width <= 0 || b.Height <= 0) return;
            int dpi = MonitorDpi(Screen.FromRectangle(b).WorkingArea);
            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(settings));
                File.WriteAllText(settings, string.Join(",", b.X, b.Y, (b.Width * 96 + dpi / 2) / dpi,
                    (b.Height * 96 + dpi / 2) / dpi, WindowState == FormWindowState.Maximized ? 1 : 0));
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
    }

    [STAThread]
    static void Main(string[] args)
    {
        Uri start;
        bool simulation = args.Length == 3 && args[2] == "--simulate";
        if ((!simulation && args.Length != 2) || !Uri.TryCreate(args[0], UriKind.Absolute, out start) ||
            start.Scheme != "http" || start.Host != "127.0.0.1")
            return;

        try { SetProcessDpiAwarenessContext(new IntPtr(-4)); } // Per-monitor v2
        catch (EntryPointNotFoundException) { SetProcessDPIAware(); }
        SetCurrentProcessExplicitAppUserModelID("HPCWorkbench.Desktop");
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        using (var window = new WorkbenchForm(simulation))
        using (var web = new WebView2())
        using (var icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath))
        {
            window.Text = "HPC Workbench";
            window.Icon = icon;
            web.Dock = DockStyle.Fill;
            window.Controls.Add(web);
            window.Shown += async delegate
            {
                try
                {
                    var options = new CoreWebView2EnvironmentOptions(
                        "--disable-sync --disable-features=msImplicitSignin,msEdgeSync");
                    var environment = await CoreWebView2Environment.CreateAsync(null, args[1], options);
                    if (window.IsDisposed) return;
                    await web.EnsureCoreWebView2Async(environment);
                    if (window.IsDisposed) return;
                    var core = web.CoreWebView2;
                    core.Settings.AreDevToolsEnabled = false;
                    core.Settings.AreDefaultContextMenusEnabled = false;
                    core.Settings.AreBrowserAcceleratorKeysEnabled = false;
                    core.Settings.AreHostObjectsAllowed = false;
                    core.Settings.IsWebMessageEnabled = false;
                    core.Settings.IsPasswordAutosaveEnabled = false;
                    core.Settings.IsGeneralAutofillEnabled = false;
                    core.NavigationStarting += (sender, e) =>
                    {
                        if (e.Uri == start.AbsoluteUri) return;
                        e.Cancel = true;
                        TryOpenGithubRepo(e.Uri, e.IsUserInitiated);
                    };
                    core.NewWindowRequested += (sender, e) =>
                    {
                        e.Handled = true;
                        TryOpenGithubRepo(e.Uri, e.IsUserInitiated);
                    };
                    core.DownloadStarting += (sender, e) => e.Cancel = true;
                    core.PermissionRequested += (sender, e) => e.State = CoreWebView2PermissionState.Deny;
                    core.Navigate(start.AbsoluteUri);
                }
                catch (Exception error)
                {
                    if (window.IsDisposed) return;
                    MessageBox.Show(window, "无法打开工作台界面。请检查 WebView2 Runtime。\n" +
                                    error.GetType().Name, "HPC Workbench", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    window.Close();
                }
            };
            Application.Run(window);
        }
    }
}
