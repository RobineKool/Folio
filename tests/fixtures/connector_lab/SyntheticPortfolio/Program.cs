using System.Globalization;
using System.IO;
using System.Text.Json;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Threading;

internal static class Program {
    [STAThread]
    private static void Main(string[] args) {
        string state = args.Length == 2 && args[0] == "--state" ? Path.GetFullPath(args[1]) : Path.Combine(AppContext.BaseDirectory,"source-state.json");
        new Application().Run(new SourceWindow(state));
    }
}

internal sealed class SourceWindow : Window {
    private readonly string? statePath;
    private readonly StackPanel panel = new() { Margin = new Thickness(28) };
    private readonly DispatcherTimer timer = new() { Interval = TimeSpan.FromMilliseconds(250) };
    private string previous = "";
    internal SourceWindow(string? path) {
        statePath = path; Title = "Synthetic Portfolio SDK"; Width = 540; Height = 690;
        Background = new SolidColorBrush(Color.FromRgb(238,244,250)); FontFamily = new FontFamily("Segoe UI"); FontSize = 18;
        AutomationProperties.SetAutomationId(this,"SyntheticPortfolioRoot");
        Content = panel; timer.Tick += (_,_) => Refresh(); Closed += (_,_) => timer.Stop();
        Refresh(); timer.Start();
    }
    private TextBlock Add(string text, string id) {
        var block = new TextBlock { Text = text, Margin = new Thickness(0,3,0,3) };
        AutomationProperties.SetAutomationId(block,id); panel.Children.Add(block); return block;
    }
    private void Refresh() {
        try {
            string raw = statePath is null ? "{}" : File.ReadAllText(statePath);
            if (raw == previous) return;
            if (raw.Length > 4096) throw new InvalidDataException();
            using var document = JsonDocument.Parse(raw); var config = document.RootElement;
            string Value(string name, string fallback) => config.TryGetProperty(name,out var field) ? field.GetString() ?? fallback : fallback;
            string version = Value("desktop","v1"); string fault = Value("desktop_fault","none");
            bool second = version == "v2";
            string account = Value("identity","same") == "same" ? "12345678" : "99990000";
            panel.Children.Clear();
            Add("独立开发验收 · 全部为合成数据","fixture-notice"); Add("Source version: " + version,"fixture-version");
            Add("Account: " + account,"account"); Add(second ? "Overview" : "Assets","start"); Add("(USD)","currency");
            string[] labels = second ? ["Cash ready","Cash reserved","Total net","Equities"] : ["Available","Frozen","Net assets","Positions"];
            decimal[] amounts = [25.50m,2.50m,fault == "crosscheck" ? 129.00m : 128.00m,100.00m];
            for (int i=0;i<labels.Length;i++) {
                var label = Add(fault == "missing" && i == 1 ? "Unknown field" : labels[i],"field-"+i);
                var value = Add(amounts[i].ToString("F2",CultureInfo.InvariantCulture),"value-"+i);
                if (fault == "hidden" && i == 1) { label.Visibility=Visibility.Collapsed;value.Visibility=Visibility.Collapsed; }
            }
            Add("Orders","end"); previous=raw;
        } catch {
            panel.Children.Clear(); Add("Synthetic state unavailable","fixture-error"); previous="";
        }
    }
}
