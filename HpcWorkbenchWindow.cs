using System;
using System.Drawing;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

[assembly: AssemblyTitle("HPC Workbench")]
[assembly: AssemblyProduct("HPC Workbench")]

static class HpcWorkbenchWindow
{
    [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
    static extern int SetCurrentProcessExplicitAppUserModelID(string appId);

    [STAThread]
    static void Main(string[] args)
    {
        Uri start;
        if (args.Length != 2 || !Uri.TryCreate(args[0], UriKind.Absolute, out start) ||
            start.Scheme != "http" || start.Host != "127.0.0.1")
            return;

        SetCurrentProcessExplicitAppUserModelID("HPCWorkbench.Desktop");
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        using (var window = new Form())
        using (var web = new WebView2())
        using (var icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath))
        {
            window.Text = "HPC Workbench";
            window.Icon = icon;
            window.ClientSize = new Size(1200, 800);
            window.StartPosition = FormStartPosition.CenterScreen;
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
                    core.NavigationStarting += (sender, e) => e.Cancel = e.Uri != start.AbsoluteUri;
                    core.NewWindowRequested += (sender, e) => e.Handled = true;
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
