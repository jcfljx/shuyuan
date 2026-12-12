// Modern native Windows desktop GUI for Legado Book Source Generator.
// Uses full Per-Monitor DPI scaling + TableLayoutPanel / FlowLayoutPanel auto-layout
// so controls NEVER overlap or clip at any DPI (100%~200%) or window size.
using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Net;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal static class StatusWindow
{
    [DllImport("user32.dll")]
    private static extern bool SetProcessDpiAwarenessContext(IntPtr dpiContext);

    [DllImport("user32.dll")]
    private static extern bool SetProcessDPIAware();

    private static void EnableHighDpi()
    {
        try
        {
            if (SetProcessDpiAwarenessContext(new IntPtr(-4))) return;
        }
        catch { }
        try { SetProcessDPIAware(); } catch { }
    }

    [STAThread]
    private static int Main(string[] args)
    {
        if (args.Length != 3) return 2;
        Uri address;
        if (!Uri.TryCreate(args[0], UriKind.Absolute, out address) ||
            address.Scheme != "http" || address.Host != "127.0.0.1") return 2;

        EnableHighDpi();

        string dataDir = Path.GetFullPath(args[1]);
        string appExe = Path.GetFullPath(args[2]);

        string digest;
        using (SHA256 hash = SHA256.Create())
        {
            byte[] bytes = hash.ComputeHash(Encoding.UTF8.GetBytes(dataDir.ToLowerInvariant()));
            digest = BitConverter.ToString(bytes).Replace("-", "");
        }

        string lockName = "Local\\LegadoBookSourceGenerator.Window." + digest;
        bool created;
        using (Mutex mutex = new Mutex(true, lockName, out created))
        using (EventWaitHandle activate = new EventWaitHandle(false, EventResetMode.AutoReset, lockName + ".Activate"))
        {
            if (!created)
            {
                activate.Set();
                return 0;
            }

            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            using (MainForm form = new MainForm(address.AbsoluteUri.TrimEnd('/'), dataDir, appExe, activate))
            {
                Application.Run(form);
            }

            try { mutex.ReleaseMutex(); } catch { }
        }
        return 0;
    }
}

internal static class UiScale
{
    public static float Factor = 1.0f;

    public static void Init(Control c)
    {
        try
        {
            using (Graphics g = c.CreateGraphics())
            {
                Factor = Math.Max(1.0f, g.DpiX / 96.0f);
            }
        }
        catch
        {
            Factor = 1.0f;
        }
    }

    public static int S(int px)
    {
        return (int)Math.Round(px * Factor);
    }

    public static Padding Pad(int all)
    {
        int v = S(all);
        return new Padding(v);
    }

    public static Padding Pad(int left, int top, int right, int bottom)
    {
        return new Padding(S(left), S(top), S(right), S(bottom));
    }
}

internal static class Theme
{
    public static readonly Color Canvas = Color.FromArgb(243, 246, 252);
    public static readonly Color CardBg = Color.White;
    public static readonly Color CardBorder = Color.FromArgb(224, 231, 242);
    public static readonly Color SubtleBg = Color.FromArgb(248, 250, 253);

    public static readonly Color SidebarTop = Color.FromArgb(15, 23, 42);
    public static readonly Color SidebarBottom = Color.FromArgb(23, 37, 84);
    public static readonly Color SidebarText = Color.FromArgb(203, 213, 225);
    public static readonly Color SidebarMuted = Color.FromArgb(148, 163, 184);

    public static readonly Color Brand = Color.FromArgb(79, 70, 229);
    public static readonly Color BrandHover = Color.FromArgb(67, 56, 202);
    public static readonly Color BrandCyan = Color.FromArgb(14, 165, 233);
    public static readonly Color BrandSoft = Color.FromArgb(238, 242, 255);

    public static readonly Color Ok = Color.FromArgb(21, 128, 61);
    public static readonly Color OkBtn = Color.FromArgb(16, 155, 92);
    public static readonly Color OkBtnHover = Color.FromArgb(13, 134, 78);
    public static readonly Color OkSoft = Color.FromArgb(220, 252, 231);

    public static readonly Color Warn = Color.FromArgb(180, 83, 9);
    public static readonly Color WarnSoft = Color.FromArgb(254, 243, 199);

    public static readonly Color Danger = Color.FromArgb(220, 38, 38);
    public static readonly Color DangerHover = Color.FromArgb(185, 28, 28);
    public static readonly Color DangerSoft = Color.FromArgb(254, 226, 226);

    public static readonly Color TextMain = Color.FromArgb(15, 23, 42);
    public static readonly Color TextSecondary = Color.FromArgb(51, 65, 85);
    public static readonly Color TextMuted = Color.FromArgb(100, 116, 139);

    public static readonly Color TerminalBg = Color.FromArgb(11, 17, 32);
    public static readonly Color TerminalHeader = Color.FromArgb(17, 25, 46);
    public static readonly Color TerminalText = Color.FromArgb(212, 222, 238);

    public static GraphicsPath RoundedRect(Rectangle rect, int radius)
    {
        GraphicsPath path = new GraphicsPath();
        int d = Math.Max(2, radius * 2);
        if (d > rect.Width) d = Math.Max(2, rect.Width);
        if (d > rect.Height) d = Math.Max(2, rect.Height);
        Rectangle arc = new Rectangle(rect.Location, new Size(d, d));
        path.AddArc(arc, 180, 90);
        arc.X = rect.Right - d;
        path.AddArc(arc, 270, 90);
        arc.Y = rect.Bottom - d;
        path.AddArc(arc, 0, 90);
        arc.X = rect.Left;
        path.AddArc(arc, 90, 90);
        path.CloseFigure();
        return path;
    }
}

internal sealed class SidebarPanel : Panel
{
    public SidebarPanel()
    {
        DoubleBuffered = true;
        ResizeRedraw = true;
    }

    protected override void OnPaintBackground(PaintEventArgs e)
    {
        Rectangle r = ClientRectangle;
        if (r.Width <= 0 || r.Height <= 0) return;
        using (LinearGradientBrush br = new LinearGradientBrush(r, Theme.SidebarTop, Theme.SidebarBottom, 135f))
        {
            e.Graphics.FillRectangle(br, r);
        }
        using (Pen p = new Pen(Color.FromArgb(36, 255, 255, 255), 1f))
        {
            e.Graphics.DrawLine(p, r.Right - 1, 0, r.Right - 1, r.Bottom);
        }
    }
}

internal sealed class BrandLogoBox : Control
{
    public BrandLogoBox()
    {
        SetStyle(ControlStyles.SupportsTransparentBackColor | ControlStyles.OptimizedDoubleBuffer | ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint, true);
        BackColor = Color.Transparent;
        int sz = UiScale.S(40);
        Size = new Size(sz, sz);
        MinimumSize = Size;
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        Graphics g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        Rectangle r = new Rectangle(0, 0, Width - 1, Height - 1);
        using (GraphicsPath path = Theme.RoundedRect(r, UiScale.S(11)))
        using (LinearGradientBrush br = new LinearGradientBrush(r, Theme.Brand, Theme.BrandCyan, 135f))
        {
            g.FillPath(br, path);
        }
        using (Font f = new Font("Microsoft YaHei UI", 13.5f, FontStyle.Bold))
        {
            TextRenderer.DrawText(g, "书", f, new Rectangle(0, 0, Width, Height), Color.White,
                TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);
        }
    }
}

internal sealed class ModernNavButton : Control
{
    private bool _hovered;
    private bool _active;
    public string Glyph = "";

    public bool Active
    {
        get { return _active; }
        set { _active = value; Invalidate(); }
    }

    public ModernNavButton(string glyph, string text)
    {
        Glyph = glyph;
        Text = text;
        SetStyle(ControlStyles.SupportsTransparentBackColor | ControlStyles.OptimizedDoubleBuffer | ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint, true);
        BackColor = Color.Transparent;
        Cursor = Cursors.Hand;
        Height = UiScale.S(44);
        Font = new Font("Microsoft YaHei UI", 9.8f, FontStyle.Regular);
    }

    protected override void OnMouseEnter(EventArgs e) { _hovered = true; Invalidate(); base.OnMouseEnter(e); }
    protected override void OnMouseLeave(EventArgs e) { _hovered = false; Invalidate(); base.OnMouseLeave(e); }

    protected override void OnPaint(PaintEventArgs e)
    {
        Graphics g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        Rectangle r = new Rectangle(0, 1, Width - 1, Height - 3);
        if (_active)
        {
            using (GraphicsPath path = Theme.RoundedRect(r, UiScale.S(10)))
            using (LinearGradientBrush br = new LinearGradientBrush(r, Color.FromArgb(67, 56, 202), Color.FromArgb(30, 64, 175), 0f))
            {
                g.FillPath(br, path);
            }
            using (GraphicsPath bar = Theme.RoundedRect(new Rectangle(UiScale.S(3), UiScale.S(9), UiScale.S(4), Height - UiScale.S(18)), UiScale.S(2)))
            using (SolidBrush br = new SolidBrush(Theme.BrandCyan))
            {
                g.FillPath(br, bar);
            }
        }
        else if (_hovered)
        {
            using (GraphicsPath path = Theme.RoundedRect(r, UiScale.S(10)))
            using (SolidBrush br = new SolidBrush(Color.FromArgb(38, 255, 255, 255)))
            {
                g.FillPath(br, path);
            }
        }

        Color fg = _active ? Color.White : (_hovered ? Color.FromArgb(236, 242, 252) : Theme.SidebarText);
        int gLeft = UiScale.S(14);
        int gWidth = UiScale.S(24);
        int tLeft = UiScale.S(42);
        using (Font f = new Font(Font.FontFamily, 9.8f, _active ? FontStyle.Bold : FontStyle.Regular))
        {
            TextRenderer.DrawText(g, Glyph, f, new Rectangle(gLeft, 0, gWidth, Height), _active ? Theme.BrandCyan : fg,
                TextFormatFlags.VerticalCenter | TextFormatFlags.HorizontalCenter);
            TextRenderer.DrawText(g, Text, f, new Rectangle(tLeft, 0, Width - tLeft - UiScale.S(8), Height), fg,
                TextFormatFlags.VerticalCenter | TextFormatFlags.Left | TextFormatFlags.EndEllipsis);
        }
    }
}

internal sealed class RoundedCard : Panel
{
    public int Radius = 14;
    public Color FillColor = Theme.CardBg;
    public Color BorderColor = Theme.CardBorder;

    public RoundedCard()
    {
        DoubleBuffered = true;
        ResizeRedraw = true;
        BackColor = Theme.Canvas;
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        Graphics g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        int rad = UiScale.S(Radius);
        Rectangle shadowRect = new Rectangle(1, UiScale.S(2), Math.Max(4, Width - 3), Math.Max(4, Height - UiScale.S(3) - 1));
        Rectangle r = new Rectangle(1, 1, Math.Max(4, Width - 3), Math.Max(4, Height - UiScale.S(3) - 1));
        using (GraphicsPath sp = Theme.RoundedRect(shadowRect, rad))
        using (SolidBrush sb = new SolidBrush(Color.FromArgb(14, 15, 23, 42)))
        {
            g.FillPath(sb, sp);
        }
        using (GraphicsPath path = Theme.RoundedRect(r, rad))
        using (SolidBrush br = new SolidBrush(FillColor))
        using (Pen pen = new Pen(BorderColor, 1f))
        {
            g.FillPath(br, path);
            g.DrawPath(pen, path);
        }
    }
}

internal sealed class HeroBannerPanel : Panel
{
    public HeroBannerPanel()
    {
        DoubleBuffered = true;
        ResizeRedraw = true;
        BackColor = Theme.Canvas;
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        Graphics g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        Rectangle r = new Rectangle(1, 1, Math.Max(4, Width - 3), Math.Max(4, Height - UiScale.S(3) - 1));
        using (GraphicsPath path = Theme.RoundedRect(r, UiScale.S(16)))
        {
            using (LinearGradientBrush br = new LinearGradientBrush(
                r, Color.FromArgb(55, 48, 163), Color.FromArgb(2, 132, 199), 145f))
            {
                ColorBlend blend = new ColorBlend(3);
                blend.Colors = new Color[] { Color.FromArgb(55, 48, 163), Color.FromArgb(79, 70, 229), Color.FromArgb(2, 132, 199) };
                blend.Positions = new float[] { 0f, 0.52f, 1f };
                br.InterpolationColors = blend;
                g.FillPath(br, path);
            }
            g.SetClip(path);
            int d1 = UiScale.S(240);
            int d2 = UiScale.S(200);
            using (SolidBrush glow1 = new SolidBrush(Color.FromArgb(34, 56, 189, 248)))
            {
                g.FillEllipse(glow1, Width - d1 + UiScale.S(40), -UiScale.S(70), d1, d1);
            }
            using (SolidBrush glow2 = new SolidBrush(Color.FromArgb(26, 192, 132, 252)))
            {
                g.FillEllipse(glow2, -UiScale.S(50), Height - UiScale.S(100), d2, d2);
            }
            g.ResetClip();
            using (Pen border = new Pen(Color.FromArgb(48, 255, 255, 255), 1f))
            {
                g.DrawPath(border, path);
            }
        }
    }
}

internal enum ButtonVariant { Primary, Success, Danger, Secondary, SidebarDanger }

internal sealed class ModernButton : Control
{
    private bool _hovered;
    private bool _pressed;
    public ButtonVariant Variant = ButtonVariant.Primary;
    public int Radius = 9;
    private int _padX = 16;

    public ModernButton(string text, int minWidthDp, int heightDp, ButtonVariant variant)
    {
        Variant = variant;
        SetStyle(ControlStyles.SupportsTransparentBackColor | ControlStyles.OptimizedDoubleBuffer | ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint, true);
        BackColor = Color.Transparent;
        Cursor = Cursors.Hand;
        Font = new Font("Microsoft YaHei UI", 9.0f, variant == ButtonVariant.Primary || variant == ButtonVariant.Success || variant == ButtonVariant.SidebarDanger ? FontStyle.Bold : FontStyle.Regular);
        Text = text;
        Height = UiScale.S(heightDp);
        FitWidth(minWidthDp);
    }

    public void FitWidth(int minWidthDp)
    {
        Size measured = TextRenderer.MeasureText(Text ?? "", Font);
        int w = Math.Max(UiScale.S(minWidthDp), measured.Width + UiScale.S(_padX * 2));
        Width = w;
        MinimumSize = new Size(w, Height);
    }

    protected override void OnTextChanged(EventArgs e)
    {
        base.OnTextChanged(e);
        if (Font != null)
        {
            Size measured = TextRenderer.MeasureText(Text ?? "", Font);
            int need = measured.Width + UiScale.S(_padX * 2);
            if (need > Width)
            {
                Width = need;
                MinimumSize = new Size(need, Height);
            }
        }
        Invalidate();
    }

    protected override void OnMouseEnter(EventArgs e) { _hovered = true; Invalidate(); base.OnMouseEnter(e); }
    protected override void OnMouseLeave(EventArgs e) { _hovered = false; _pressed = false; Invalidate(); base.OnMouseLeave(e); }
    protected override void OnMouseDown(MouseEventArgs e) { _pressed = true; Invalidate(); base.OnMouseDown(e); }
    protected override void OnMouseUp(MouseEventArgs e) { _pressed = false; Invalidate(); base.OnMouseUp(e); }
    protected override void OnEnabledChanged(EventArgs e) { Cursor = Enabled ? Cursors.Hand : Cursors.Default; Invalidate(); base.OnEnabledChanged(e); }

    protected override void OnPaint(PaintEventArgs e)
    {
        Graphics g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        Rectangle r = new Rectangle(0, 0, Width - 1, Height - 1);

        Color bg = Theme.Brand;
        Color fg = Color.White;
        Color border = Color.Transparent;

        if (!Enabled)
        {
            bg = Variant == ButtonVariant.SidebarDanger ? Color.FromArgb(30, 255, 255, 255) : Color.FromArgb(226, 232, 240);
            fg = Color.FromArgb(148, 163, 184);
        }
        else if (Variant == ButtonVariant.Primary)
        {
            bg = _pressed ? Color.FromArgb(55, 48, 163) : (_hovered ? Theme.BrandHover : Theme.Brand);
        }
        else if (Variant == ButtonVariant.Success)
        {
            bg = _pressed ? Color.FromArgb(11, 114, 66) : (_hovered ? Theme.OkBtnHover : Theme.OkBtn);
        }
        else if (Variant == ButtonVariant.Danger)
        {
            bg = _pressed ? Color.FromArgb(153, 27, 27) : (_hovered ? Theme.DangerHover : Theme.Danger);
        }
        else if (Variant == ButtonVariant.SidebarDanger)
        {
            bg = _hovered ? Color.FromArgb(153, 27, 27) : Color.FromArgb(88, 28, 42);
            fg = Color.FromArgb(254, 226, 226);
            border = Color.FromArgb(185, 68, 78);
        }
        else
        {
            bg = _pressed ? Color.FromArgb(226, 232, 240) : (_hovered ? Color.FromArgb(241, 245, 252) : Color.White);
            fg = Theme.TextMain;
            border = _hovered ? Color.FromArgb(165, 180, 252) : Theme.CardBorder;
        }

        using (GraphicsPath path = Theme.RoundedRect(r, UiScale.S(Radius)))
        using (SolidBrush br = new SolidBrush(bg))
        {
            g.FillPath(br, path);
            if (border != Color.Transparent)
            {
                using (Pen pen = new Pen(border, 1f)) g.DrawPath(pen, path);
            }
        }
        TextRenderer.DrawText(g, Text, Font, new Rectangle(0, 0, Width, Height), fg,
            TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine);
    }
}

internal sealed class RoundedInputShell : Panel
{
    public readonly TextBox Inner;
    private bool _focused;
    public Color IdleBorder = Color.FromArgb(203, 213, 225);
    public Color FocusBorder = Theme.Brand;
    public int Radius = 9;

    public RoundedInputShell(int heightDp, float fontSize)
    {
        SetStyle(ControlStyles.SupportsTransparentBackColor | ControlStyles.OptimizedDoubleBuffer | ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint, true);
        ResizeRedraw = true;
        BackColor = Color.Transparent;

        Inner = new TextBox();
        Inner.BorderStyle = BorderStyle.None;
        Inner.BackColor = Color.White;
        Inner.ForeColor = Theme.TextMain;
        Inner.Font = new Font("Microsoft YaHei UI", fontSize);
        Inner.GotFocus += delegate { _focused = true; Invalidate(); };
        Inner.LostFocus += delegate { _focused = false; Invalidate(); };

        int h = Math.Max(UiScale.S(heightDp), Inner.PreferredHeight + UiScale.S(12));
        Height = h;
        MinimumSize = new Size(UiScale.S(80), h);

        Controls.Add(Inner);
        Resize += delegate { PositionInner(); };
        PositionInner();
    }

    private void PositionInner()
    {
        int padX = UiScale.S(10);
        int innerH = Math.Max(16, Inner.PreferredHeight);
        int top = Math.Max(3, (Height - innerH) / 2);
        Inner.Location = new Point(padX, top);
        Inner.Width = Math.Max(30, Width - padX * 2);
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        Graphics g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        Rectangle r = new Rectangle(0, 0, Width - 1, Height - 1);
        using (GraphicsPath path = Theme.RoundedRect(r, UiScale.S(Radius)))
        using (SolidBrush br = new SolidBrush(Color.White))
        using (Pen pen = new Pen(_focused ? FocusBorder : IdleBorder, _focused ? 1.8f : 1f))
        {
            g.FillPath(br, path);
            g.DrawPath(pen, path);
        }
    }
}

internal sealed class ModernProgressBar : Control
{
    private int _value;
    public int Value
    {
        get { return _value; }
        set { _value = Math.Max(0, Math.Min(100, value)); Invalidate(); }
    }

    public ModernProgressBar()
    {
        DoubleBuffered = true;
        Height = UiScale.S(10);
        MinimumSize = new Size(UiScale.S(60), Height);
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        Graphics g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        Rectangle track = new Rectangle(0, 0, Width - 1, Height - 1);
        int rad = Math.Max(2, Height / 2);
        using (GraphicsPath tp = Theme.RoundedRect(track, rad))
        using (SolidBrush tb = new SolidBrush(Color.FromArgb(226, 232, 240)))
        {
            g.FillPath(tb, tp);
        }
        if (_value > 0)
        {
            int fillW = Math.Max(Height, (int)Math.Round((Width - 1) * (_value / 100.0)));
            Rectangle fill = new Rectangle(0, 0, Math.Min(Width - 1, fillW), Height - 1);
            using (GraphicsPath fp = Theme.RoundedRect(fill, rad))
            using (LinearGradientBrush fb = new LinearGradientBrush(fill, Theme.Brand, Theme.BrandCyan, 0f))
            {
                g.FillPath(fb, fp);
            }
        }
    }
}

internal sealed class StatusPill : Control
{
    private Color _bg = Color.FromArgb(226, 232, 240);
    private Color _fg = Theme.TextMuted;

    public StatusPill(string text)
    {
        SetStyle(ControlStyles.SupportsTransparentBackColor | ControlStyles.OptimizedDoubleBuffer | ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint, true);
        BackColor = Color.Transparent;
        Font = new Font("Microsoft YaHei UI", 8.8f, FontStyle.Bold);
        Height = UiScale.S(28);
        SetState(text, _bg, _fg);
    }

    public void SetState(string text, Color bg, Color fg)
    {
        Text = text;
        _bg = bg;
        _fg = fg;
        Size measured = TextRenderer.MeasureText(text ?? "", Font);
        int w = Math.Max(UiScale.S(92), measured.Width + UiScale.S(34));
        Size = new Size(w, UiScale.S(28));
        MinimumSize = Size;
        Invalidate();
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        Graphics g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        Rectangle r = new Rectangle(0, 0, Width - 1, Height - 1);
        using (GraphicsPath p = Theme.RoundedRect(r, Height / 2))
        using (SolidBrush br = new SolidBrush(_bg))
        {
            g.FillPath(br, p);
        }
        int dotSize = UiScale.S(7);
        int dotLeft = UiScale.S(11);
        using (SolidBrush dot = new SolidBrush(_fg))
        {
            g.FillEllipse(dot, dotLeft, (Height - dotSize) / 2, dotSize, dotSize);
        }
        int tLeft = dotLeft + dotSize + UiScale.S(6);
        TextRenderer.DrawText(g, Text, Font, new Rectangle(tLeft, 0, Width - tLeft - UiScale.S(8), Height), _fg,
            TextFormatFlags.VerticalCenter | TextFormatFlags.Left | TextFormatFlags.SingleLine);
    }
}

internal sealed class CompactFlowPanel : FlowLayoutPanel
{
    public CompactFlowPanel()
    {
        AutoSize = true;
        AutoSizeMode = AutoSizeMode.GrowAndShrink;
        WrapContents = true;
        Height = 1;
    }

    public override Size GetPreferredSize(Size proposedSize)
    {
        int w = proposedSize.Width;
        if (w <= 1 || w >= 100000)
        {
            if (Parent != null && Parent.ClientSize.Width > 120)
                w = Parent.ClientSize.Width - Parent.Padding.Horizontal - Margin.Horizontal;
            else
                w = UiScale.S(820);
        }
        return base.GetPreferredSize(new Size(Math.Max(UiScale.S(120), w), 0));
    }
}

internal sealed class ApiResponse
{
    public int StatusCode;
    public string Body;
    public string ContentDisposition;
    public string Error;
    public bool Ok { get { return StatusCode >= 200 && StatusCode < 300 && string.IsNullOrEmpty(Error); } }
}

internal sealed class MainForm : Form
{
    private readonly string _baseUrl;
    private readonly string _dataDir;
    private readonly string _appExe;
    private readonly EventWaitHandle _activateEvent;
    private readonly System.Windows.Forms.Timer _watchTimer;
    private readonly System.Windows.Forms.Timer _pollTimer;

    private ModernNavButton _navGen;
    private ModernNavButton _navSources;
    private ModernNavButton _navSettings;
    private Panel _pageGen;
    private Panel _pageSources;
    private Panel _pageSettings;

    // Page 1: Generate
    private RoundedInputShell _urlInput;
    private RoundedInputShell _keywordInput;
    private CheckBox _chkAutoTest;
    private CheckBox _chkAutoRepair;
    private CheckBox _chkExplore;
    private CheckBox _chkBrowser;
    private CheckBox _chkAi;
    private CheckBox _chkTestMode;
    private ModernButton _btnToggleHints;
    private TableLayoutPanel _hintsGrid;
    private RoundedInputShell _detailSampleInput;
    private RoundedInputShell _tocSampleInput;
    private RoundedInputShell _contentSampleInput;
    private ModernButton _btnGenerate;
    private ModernButton _btnCancel;
    private ModernProgressBar _progressBar;
    private Label _lblStage;
    private Label _lblPercent;
    private TextBox _logBox;
    private Label _lblLogCount;
    private StatusPill _resultPill;
    private Label _lblResultSummary;
    private ListView _checksList;
    private ModernButton _btnSaveJson;
    private ModernButton _btnCopyJson;
    private ModernButton _btnViewJson;

    // Page 2: Sources
    private RoundedInputShell _sourceSearchInput;
    private Label _lblSourceCount;
    private ListView _sourcesList;
    private ModernButton _btnTestSelected;

    // Page 3: Settings
    private NumericUpDown _numTimeout;
    private NumericUpDown _numMaxRequests;
    private CheckBox _chkSetBrowser;
    private CheckBox _chkSetTestMode;
    private ComboBox _cmbAiProvider;
    private RoundedInputShell _txtAiBaseUrl;
    private RoundedInputShell _txtAiModel;
    private RoundedInputShell _txtAiKey;
    private Label _lblAiKeyStatus;
    private ModernButton _btnSaveSettings;

    // Runtime state
    private string _currentTaskId = "";
    private bool _pollingBusy = false;
    private int _renderedLogCount = 0;
    private int _lastSourceId = 0;
    private bool _lastSourceVerified = false;
    private string _lastSiteName = "";
    private bool _quitTriggered = false;
    private bool _trayVisible = false;
    private bool _hintsExpanded = false;
    private List<Dictionary<string, object>> _cachedSources = new List<Dictionary<string, object>>();

    public MainForm(string baseUrl, string dataDir, string appExe, EventWaitHandle activateEvent)
    {
        _baseUrl = baseUrl;
        _dataDir = dataDir;
        _appExe = appExe;
        _activateEvent = activateEvent;
        _trayVisible = ReadTrayVisible();

        AutoScaleMode = AutoScaleMode.None;
        UiScale.Init(this);

        Text = "智能书源生成器 · Legado 3.25";
        Rectangle wa = Screen.PrimaryScreen.WorkingArea;
        int initW = Math.Min(wa.Width - UiScale.S(60), UiScale.S(1120));
        int initH = Math.Min(wa.Height - UiScale.S(60), UiScale.S(760));
        ClientSize = new Size(initW, initH);
        MinimumSize = new Size(Math.Min(wa.Width, UiScale.S(900)), Math.Min(wa.Height, UiScale.S(620)));
        StartPosition = FormStartPosition.CenterScreen;
        Font = new Font("Microsoft YaHei UI", 9.5f);
        BackColor = Theme.Canvas;
        ForeColor = Theme.TextMain;
        DoubleBuffered = true;
        try { Icon = Icon.ExtractAssociatedIcon(_appExe); } catch { }

        BuildShell();

        _watchTimer = new System.Windows.Forms.Timer();
        _watchTimer.Interval = 400;
        _watchTimer.Tick += OnWatchTick;
        _watchTimer.Start();

        _pollTimer = new System.Windows.Forms.Timer();
        _pollTimer.Interval = 450;
        _pollTimer.Tick += OnPollTick;

        Shown += delegate
        {
            _urlInput.Inner.Focus();
            ResizeCheckColumns();
            ResizeSourceColumns();
            LoadSourcesAsync();
            LoadSettingsAsync();
        };

        FormClosing += OnFormClosing;
    }

    private void BuildShell()
    {
        // Left sidebar using TableLayoutPanel (zero overlapping possible)
        SidebarPanel sidebar = new SidebarPanel();
        sidebar.Dock = DockStyle.Left;
        sidebar.Width = UiScale.S(232);
        sidebar.Padding = UiScale.Pad(14, 18, 14, 16);

        TableLayoutPanel sideLayout = new TableLayoutPanel();
        sideLayout.Dock = DockStyle.Fill;
        sideLayout.BackColor = Color.Transparent;
        sideLayout.ColumnCount = 1;
        sideLayout.RowCount = 3;
        sideLayout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100f));
        sideLayout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        sideLayout.RowStyles.Add(new RowStyle(SizeType.Percent, 100f));
        sideLayout.RowStyles.Add(new RowStyle(SizeType.AutoSize));

        // Brand row
        TableLayoutPanel brandRow = new TableLayoutPanel();
        brandRow.AutoSize = true;
        brandRow.Dock = DockStyle.Top;
        brandRow.BackColor = Color.Transparent;
        brandRow.ColumnCount = 2;
        brandRow.RowCount = 2;
        brandRow.Margin = UiScale.Pad(2, 0, 2, 18);
        brandRow.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
        brandRow.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100f));
        brandRow.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        brandRow.RowStyles.Add(new RowStyle(SizeType.AutoSize));

        BrandLogoBox logo = new BrandLogoBox();
        logo.Margin = UiScale.Pad(0, 2, 10, 0);
        brandRow.Controls.Add(logo, 0, 0);
        brandRow.SetRowSpan(logo, 2);

        Label brandTitle = new Label
        {
            Text = "智能书源生成器",
            Font = new Font("Microsoft YaHei UI", 11.2f, FontStyle.Bold),
            ForeColor = Color.White,
            BackColor = Color.Transparent,
            AutoSize = true,
            Margin = UiScale.Pad(0, 2, 0, 0)
        };
        Label brandSub = new Label
        {
            Text = "Legado 3.25 Studio",
            Font = new Font("Microsoft YaHei UI", 8.2f),
            ForeColor = Theme.SidebarMuted,
            BackColor = Color.Transparent,
            AutoSize = true,
            Margin = UiScale.Pad(0, 2, 0, 0)
        };
        brandRow.Controls.Add(brandTitle, 1, 0);
        brandRow.Controls.Add(brandSub, 1, 1);

        // Nav stack
        TableLayoutPanel navStack = new TableLayoutPanel();
        navStack.Dock = DockStyle.Top;
        navStack.AutoSize = true;
        navStack.BackColor = Color.Transparent;
        navStack.ColumnCount = 1;
        navStack.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100f));

        _navGen = new ModernNavButton("✦", "智能生成") { Dock = DockStyle.Top, Active = true, Margin = UiScale.Pad(0, 0, 0, 6) };
        _navGen.Click += delegate { SwitchPage(0); };
        _navSources = new ModernNavButton("▤", "书源管理") { Dock = DockStyle.Top, Margin = UiScale.Pad(0, 0, 0, 6) };
        _navSources.Click += delegate { SwitchPage(1); };
        _navSettings = new ModernNavButton("⚙", "设置与工具") { Dock = DockStyle.Top, Margin = UiScale.Pad(0, 0, 0, 6) };
        _navSettings.Click += delegate { SwitchPage(2); };

        navStack.Controls.Add(_navGen, 0, 0);
        navStack.Controls.Add(_navSources, 0, 1);
        navStack.Controls.Add(_navSettings, 0, 2);

        // Bottom sidebar status stack
        TableLayoutPanel sideBottom = new TableLayoutPanel();
        sideBottom.Dock = DockStyle.Bottom;
        sideBottom.AutoSize = true;
        sideBottom.BackColor = Color.Transparent;
        sideBottom.ColumnCount = 1;
        sideBottom.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100f));

        Label lblOnline = new Label
        {
            Text = "●  本地服务运行中",
            ForeColor = Color.FromArgb(74, 222, 128),
            BackColor = Color.Transparent,
            Font = new Font("Microsoft YaHei UI", 8.8f, FontStyle.Bold),
            AutoSize = true,
            Margin = UiScale.Pad(4, 0, 4, 4)
        };
        Label lblAddr = new Label
        {
            Text = _baseUrl.Replace("http://", ""),
            ForeColor = Theme.SidebarMuted,
            BackColor = Color.Transparent,
            Font = new Font("Consolas", 8.5f),
            AutoSize = true,
            Margin = UiScale.Pad(4, 0, 4, 4)
        };
        Label lblCloseTip = new Label
        {
            Text = _trayVisible ? "关闭窗口保留托盘运行\n彻底退出请点下方按钮" : "关闭窗口自动停止服务",
            ForeColor = Theme.SidebarMuted,
            BackColor = Color.Transparent,
            Font = new Font("Microsoft YaHei UI", 8.0f),
            AutoSize = true,
            Margin = UiScale.Pad(4, 0, 4, 12)
        };
        ModernButton btnQuit = new ModernButton("退出程序", 180, 34, ButtonVariant.SidebarDanger)
        {
            Dock = DockStyle.Top,
            Margin = UiScale.Pad(2, 0, 2, 0)
        };
        btnQuit.Click += delegate { TriggerQuitAndClose(); };

        sideBottom.Controls.Add(lblOnline, 0, 0);
        sideBottom.Controls.Add(lblAddr, 0, 1);
        sideBottom.Controls.Add(lblCloseTip, 0, 2);
        sideBottom.Controls.Add(btnQuit, 0, 3);

        sideLayout.Controls.Add(brandRow, 0, 0);
        sideLayout.Controls.Add(navStack, 0, 1);
        sideLayout.Controls.Add(sideBottom, 0, 2);
        sidebar.Controls.Add(sideLayout);

        // Main right content container
        Panel contentHost = new Panel();
        contentHost.Dock = DockStyle.Fill;
        contentHost.BackColor = Theme.Canvas;
        contentHost.Padding = UiScale.Pad(18, 16, 18, 16);

        _pageGen = new Panel { Dock = DockStyle.Fill, BackColor = Theme.Canvas };
        _pageSources = new Panel { Dock = DockStyle.Fill, BackColor = Theme.Canvas, Visible = false };
        _pageSettings = new Panel { Dock = DockStyle.Fill, BackColor = Theme.Canvas, Visible = false };

        BuildGeneratePage(_pageGen);
        BuildSourcesPage(_pageSources);
        BuildSettingsPage(_pageSettings);

        contentHost.Controls.Add(_pageSettings);
        contentHost.Controls.Add(_pageSources);
        contentHost.Controls.Add(_pageGen);

        Controls.Add(contentHost);
        Controls.Add(sidebar);
    }

    private void SwitchPage(int idx)
    {
        _navGen.Active = idx == 0;
        _navSources.Active = idx == 1;
        _navSettings.Active = idx == 2;
        _pageGen.Visible = idx == 0;
        _pageSources.Visible = idx == 1;
        _pageSettings.Visible = idx == 2;
        if (idx == 1) { LoadSourcesAsync(); ResizeSourceColumns(); }
        else if (idx == 2) LoadSettingsAsync();
    }

    private void BuildGeneratePage(Panel page)
    {
        TableLayoutPanel root = new TableLayoutPanel();
        root.Dock = DockStyle.Fill;
        root.BackColor = Theme.Canvas;
        root.ColumnCount = 1;
        root.RowCount = 4;
        root.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100f));
        root.RowStyles.Add(new RowStyle(SizeType.AutoSize));       // Hero
        root.RowStyles.Add(new RowStyle(SizeType.AutoSize));       // Options
        root.RowStyles.Add(new RowStyle(SizeType.Percent, 54f));   // Progress + Logs
        root.RowStyles.Add(new RowStyle(SizeType.Percent, 46f));   // Result + Checks

        // ---- Row 0: Aurora Hero Card ----
        HeroBannerPanel hero = new HeroBannerPanel();
        hero.Height = 1;
        hero.Dock = DockStyle.Fill;
        hero.AutoSize = true;
        hero.AutoSizeMode = AutoSizeMode.GrowAndShrink;
        hero.Padding = UiScale.Pad(20, 14, 20, 16);
        hero.Margin = UiScale.Pad(0, 0, 0, 10);

        TableLayoutPanel heroGrid = new TableLayoutPanel();
        heroGrid.Height = 1;
        heroGrid.Dock = DockStyle.Top;
        heroGrid.AutoSize = true;
        heroGrid.AutoSizeMode = AutoSizeMode.GrowAndShrink;
        heroGrid.BackColor = Color.Transparent;
        heroGrid.ColumnCount = 1;
        heroGrid.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100f));

        Label eyebrow = new Label
        {
            Text = "✦  LEGADO 3.25  ·  支持分卷 / 分页合并 / 复杂倒序重排  ·  无需浏览器",
            Font = new Font("Microsoft YaHei UI", 8.2f, FontStyle.Bold),
            ForeColor = Color.FromArgb(224, 231, 255),
            BackColor = Color.Transparent,
            AutoSize = true,
            Margin = UiScale.Pad(0, 0, 0, 4)
        };
        Label heroTitle = new Label
        {
            Text = "输入小说网站网址，自动制作可导入书源",
            Font = new Font("Microsoft YaHei UI", 14.5f, FontStyle.Bold),
            ForeColor = Color.White,
            BackColor = Color.Transparent,
            AutoSize = true,
            Margin = UiScale.Pad(0, 0, 0, 12)
        };

        TableLayoutPanel urlRow = new TableLayoutPanel();
        urlRow.Dock = DockStyle.Top;
        urlRow.AutoSize = true;
        urlRow.BackColor = Color.Transparent;
        urlRow.ColumnCount = 3;
        urlRow.Margin = UiScale.Pad(0, 0, 0, 8);
        urlRow.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100f));
        urlRow.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
        urlRow.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));

        _urlInput = new RoundedInputShell(40, 10.2f);
        _urlInput.Dock = DockStyle.Fill;
        _urlInput.IdleBorder = Color.FromArgb(215, 226, 255);
        _urlInput.Margin = UiScale.Pad(0, 0, 10, 0);
        _urlInput.Inner.KeyDown += delegate(object s, KeyEventArgs e)
        {
            if (e.KeyCode == Keys.Enter)
            {
                e.SuppressKeyPress = true;
                StartGeneration();
            }
        };

        _btnGenerate = new ModernButton("✦ 开始生成", 112, 40, ButtonVariant.Success)
        {
            Radius = 10,
            Margin = UiScale.Pad(0, 0, 8, 0)
        };
        _btnGenerate.Click += delegate { StartGeneration(); };

        _btnCancel = new ModernButton("停止", 72, 40, ButtonVariant.Danger)
        {
            Radius = 10,
            Enabled = false,
            Margin = Padding.Empty
        };
        _btnCancel.Click += delegate { CancelGeneration(); };

        urlRow.Controls.Add(_urlInput, 0, 0);
        urlRow.Controls.Add(_btnGenerate, 1, 0);
        urlRow.Controls.Add(_btnCancel, 2, 0);

        Label heroNote = new Label
        {
            Text = "首页 / 分类页 / 详情页 / 目录页 / 正文页均可直接粘贴，按回车立即开始 · 不绕过验证码与付费墙",
            Font = new Font("Microsoft YaHei UI", 8.2f),
            ForeColor = Color.FromArgb(208, 224, 255),
            BackColor = Color.Transparent,
            AutoSize = true,
            Margin = Padding.Empty
        };

        heroGrid.Controls.Add(eyebrow, 0, 0);
        heroGrid.Controls.Add(heroTitle, 0, 1);
        heroGrid.Controls.Add(urlRow, 0, 2);
        heroGrid.Controls.Add(heroNote, 0, 3);
        hero.Controls.Add(heroGrid);

        // ---- Row 1: Options Card (compact height, wraps cleanly, never overlaps) ----
        RoundedCard optionsCard = new RoundedCard();
        optionsCard.Height = 1;
        optionsCard.Dock = DockStyle.Fill;
        optionsCard.AutoSize = true;
        optionsCard.AutoSizeMode = AutoSizeMode.GrowAndShrink;
        optionsCard.Padding = UiScale.Pad(14, 10, 14, 10);
        optionsCard.Margin = UiScale.Pad(0, 0, 0, 10);

        TableLayoutPanel optWrap = new TableLayoutPanel();
        optWrap.Height = 1;
        optWrap.Dock = DockStyle.Top;
        optWrap.AutoSize = true;
        optWrap.AutoSizeMode = AutoSizeMode.GrowAndShrink;
        optWrap.BackColor = Color.White;
        optWrap.ColumnCount = 1;
        optWrap.RowCount = 2;
        optWrap.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100f));
        optWrap.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        optWrap.RowStyles.Add(new RowStyle(SizeType.AutoSize));

        CompactFlowPanel optFlow = new CompactFlowPanel();
        optFlow.Dock = DockStyle.Top;
        optFlow.BackColor = Color.White;
        optFlow.Margin = Padding.Empty;

        Label lblKw = new Label
        {
            Text = "测试词",
            AutoSize = true,
            ForeColor = Theme.TextSecondary,
            BackColor = Color.White,
            Margin = UiScale.Pad(2, 7, 6, 4)
        };
        _keywordInput = new RoundedInputShell(28, 9f)
        {
            Width = UiScale.S(120),
            Margin = UiScale.Pad(0, 1, 14, 4)
        };

        _chkAutoTest = MakeCheck("自动测试", true);
        _chkAutoRepair = MakeCheck("自动修复", true);
        _chkExplore = MakeCheck("发现规则", true);
        _chkBrowser = MakeCheck("动态渲染", true);
        _chkAi = MakeCheck("AI 辅助", false);
        _chkTestMode = MakeCheck("隔离测试", false);

        _btnToggleHints = new ModernButton("指定样本 ▾", 92, 28, ButtonVariant.Secondary)
        {
            Radius = 8,
            Margin = UiScale.Pad(6, 1, 0, 4)
        };
        _btnToggleHints.Click += delegate
        {
            _hintsExpanded = !_hintsExpanded;
            _hintsGrid.Visible = _hintsExpanded;
            _btnToggleHints.Text = _hintsExpanded ? "收起样本 ▴" : "指定样本 ▾";
        };

        optFlow.Controls.AddRange(new Control[] {
            lblKw, _keywordInput, _chkAutoTest, _chkAutoRepair, _chkExplore, _chkBrowser, _chkAi, _chkTestMode, _btnToggleHints
        });

        _hintsGrid = new TableLayoutPanel();
        _hintsGrid.Dock = DockStyle.Top;
        _hintsGrid.Height = 1;
        _hintsGrid.AutoSize = true;
        _hintsGrid.AutoSizeMode = AutoSizeMode.GrowAndShrink;
        _hintsGrid.BackColor = Color.White;
        _hintsGrid.Visible = false;
        _hintsGrid.Margin = UiScale.Pad(0, 8, 0, 0);
        _hintsGrid.ColumnCount = 6;
        _hintsGrid.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
        _hintsGrid.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 33.3f));
        _hintsGrid.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
        _hintsGrid.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 33.3f));
        _hintsGrid.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
        _hintsGrid.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 33.4f));

        Label h1 = new Label { Text = "详情页", AutoSize = true, ForeColor = Theme.TextMuted, Anchor = AnchorStyles.Left, Margin = UiScale.Pad(2, 0, 6, 0) };
        _detailSampleInput = new RoundedInputShell(28, 8.8f) { Dock = DockStyle.Fill, Margin = UiScale.Pad(0, 0, 12, 0) };
        Label h2 = new Label { Text = "目录页", AutoSize = true, ForeColor = Theme.TextMuted, Anchor = AnchorStyles.Left, Margin = UiScale.Pad(0, 0, 6, 0) };
        _tocSampleInput = new RoundedInputShell(28, 8.8f) { Dock = DockStyle.Fill, Margin = UiScale.Pad(0, 0, 12, 0) };
        Label h3 = new Label { Text = "正文页", AutoSize = true, ForeColor = Theme.TextMuted, Anchor = AnchorStyles.Left, Margin = UiScale.Pad(0, 0, 6, 0) };
        _contentSampleInput = new RoundedInputShell(28, 8.8f) { Dock = DockStyle.Fill, Margin = Padding.Empty };

        _hintsGrid.Controls.Add(h1, 0, 0);
        _hintsGrid.Controls.Add(_detailSampleInput, 1, 0);
        _hintsGrid.Controls.Add(h2, 2, 0);
        _hintsGrid.Controls.Add(_tocSampleInput, 3, 0);
        _hintsGrid.Controls.Add(h3, 4, 0);
        _hintsGrid.Controls.Add(_contentSampleInput, 5, 0);

        optWrap.Controls.Add(optFlow, 0, 0);
        optWrap.Controls.Add(_hintsGrid, 0, 1);
        optionsCard.Controls.Add(optWrap);

        // ---- Row 2: Progress + Dark Terminal Logs Card ----
        RoundedCard logCard = new RoundedCard();
        logCard.Dock = DockStyle.Fill;
        logCard.Padding = UiScale.Pad(16, 12, 16, 14);
        logCard.Margin = UiScale.Pad(0, 0, 0, 10);

        TableLayoutPanel logLayout = new TableLayoutPanel();
        logLayout.Dock = DockStyle.Fill;
        logLayout.BackColor = Color.White;
        logLayout.ColumnCount = 1;
        logLayout.RowCount = 3;
        logLayout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100f));
        logLayout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        logLayout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        logLayout.RowStyles.Add(new RowStyle(SizeType.Percent, 100f));

        TableLayoutPanel stageRow = new TableLayoutPanel();
        stageRow.Dock = DockStyle.Fill;
        stageRow.AutoSize = true;
        stageRow.BackColor = Color.White;
        stageRow.ColumnCount = 2;
        stageRow.Margin = UiScale.Pad(0, 0, 0, 6);
        stageRow.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100f));
        stageRow.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));

        _lblStage = new Label
        {
            Text = "就绪 · 请输入网址并点击“开始生成”",
            Font = new Font("Microsoft YaHei UI", 9.3f, FontStyle.Bold),
            ForeColor = Theme.TextMain,
            AutoSize = true,
            AutoEllipsis = true,
            Margin = Padding.Empty
        };
        _lblPercent = new Label
        {
            Text = "0%",
            Font = new Font("Consolas", 9.5f, FontStyle.Bold),
            ForeColor = Theme.Brand,
            AutoSize = true,
            Margin = UiScale.Pad(10, 0, 0, 0)
        };
        stageRow.Controls.Add(_lblStage, 0, 0);
        stageRow.Controls.Add(_lblPercent, 1, 0);

        _progressBar = new ModernProgressBar();
        _progressBar.Dock = DockStyle.Fill;
        _progressBar.Margin = UiScale.Pad(0, 0, 0, 10);

        // Dark terminal
        Panel termWrap = new Panel { Dock = DockStyle.Fill, BackColor = Theme.TerminalBg, Margin = Padding.Empty };

        TableLayoutPanel termHead = new TableLayoutPanel();
        termHead.Dock = DockStyle.Top;
        termHead.AutoSize = true;
        termHead.BackColor = Theme.TerminalHeader;
        termHead.Padding = UiScale.Pad(10, 6, 12, 6);
        termHead.ColumnCount = 3;
        termHead.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
        termHead.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100f));
        termHead.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));

        Label dots = new Label
        {
            Text = "●  ●  ●",
            ForeColor = Color.FromArgb(148, 163, 184),
            Font = new Font("Segoe UI", 8.0f),
            AutoSize = true,
            Anchor = AnchorStyles.Left,
            Margin = UiScale.Pad(0, 0, 10, 0)
        };
        _lblLogCount = new Label
        {
            Text = "实时分析日志",
            ForeColor = Color.FromArgb(148, 163, 184),
            Font = new Font("Consolas", 8.5f),
            AutoSize = true,
            Anchor = AnchorStyles.Left,
            Margin = Padding.Empty
        };
        LinkLabel copyLogLink = new LinkLabel
        {
            Text = "复制日志",
            LinkColor = Color.FromArgb(148, 163, 184),
            ActiveLinkColor = Color.White,
            LinkBehavior = LinkBehavior.HoverUnderline,
            AutoSize = true,
            Anchor = AnchorStyles.Right,
            Margin = Padding.Empty
        };
        copyLogLink.Click += delegate
        {
            if (!string.IsNullOrEmpty(_logBox.Text))
            {
                try { Clipboard.SetText(_logBox.Text); copyLogLink.Text = "已复制"; } catch { }
            }
        };
        termHead.Controls.Add(dots, 0, 0);
        termHead.Controls.Add(_lblLogCount, 1, 0);
        termHead.Controls.Add(copyLogLink, 2, 0);

        _logBox = new TextBox();
        _logBox.Multiline = true;
        _logBox.ReadOnly = true;
        _logBox.BorderStyle = BorderStyle.None;
        _logBox.ScrollBars = ScrollBars.Vertical;
        _logBox.Dock = DockStyle.Fill;
        _logBox.BackColor = Theme.TerminalBg;
        _logBox.ForeColor = Theme.TerminalText;
        _logBox.Font = new Font("Consolas", 9.0f);

        Panel logPad = new Panel { Dock = DockStyle.Fill, BackColor = Theme.TerminalBg, Padding = UiScale.Pad(12, 8, 10, 8) };
        logPad.Controls.Add(_logBox);

        termWrap.Controls.Add(logPad);
        termWrap.Controls.Add(termHead);

        logLayout.Controls.Add(stageRow, 0, 0);
        logLayout.Controls.Add(_progressBar, 0, 1);
        logLayout.Controls.Add(termWrap, 0, 2);
        logCard.Controls.Add(logLayout);

        // ---- Row 3: Result & Checks Card ----
        RoundedCard resultCard = new RoundedCard();
        resultCard.Dock = DockStyle.Fill;
        resultCard.Padding = UiScale.Pad(16, 12, 16, 14);
        resultCard.Margin = Padding.Empty;

        TableLayoutPanel resLayout = new TableLayoutPanel();
        resLayout.Dock = DockStyle.Fill;
        resLayout.BackColor = Color.White;
        resLayout.ColumnCount = 1;
        resLayout.RowCount = 2;
        resLayout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100f));
        resLayout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        resLayout.RowStyles.Add(new RowStyle(SizeType.Percent, 100f));

        TableLayoutPanel resHeader = new TableLayoutPanel();
        resHeader.Dock = DockStyle.Fill;
        resHeader.AutoSize = true;
        resHeader.BackColor = Color.White;
        resHeader.Margin = UiScale.Pad(0, 0, 0, 10);
        resHeader.ColumnCount = 3;
        resHeader.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
        resHeader.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100f));
        resHeader.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));

        _resultPill = new StatusPill("等待生成");
        _resultPill.Anchor = AnchorStyles.Left;
        _resultPill.Margin = UiScale.Pad(0, 2, 10, 2);

        _lblResultSummary = new Label
        {
            Text = "生成完成后可在此一键保存 JSON 文件或复制到剪贴板，直接导入阅读 APP。",
            ForeColor = Theme.TextSecondary,
            BackColor = Color.White,
            AutoSize = false,
            AutoEllipsis = true,
            Dock = DockStyle.Fill,
            TextAlign = ContentAlignment.MiddleLeft,
            Margin = UiScale.Pad(0, 0, 12, 0)
        };

        FlowLayoutPanel resBtns = new FlowLayoutPanel();
        resBtns.AutoSize = true;
        resBtns.WrapContents = false;
        resBtns.BackColor = Color.White;
        resBtns.Margin = Padding.Empty;

        _btnSaveJson = new ModernButton("⬇ 保存 JSON", 104, 32, ButtonVariant.Success) { Enabled = false, Margin = UiScale.Pad(0, 0, 8, 0) };
        _btnSaveJson.Click += delegate { ExportSourceToFile(_lastSourceId, _lastSiteName, _lastSourceVerified); };

        _btnCopyJson = new ModernButton("复制 JSON", 92, 32, ButtonVariant.Primary) { Enabled = false, Margin = UiScale.Pad(0, 0, 8, 0) };
        _btnCopyJson.Click += delegate { CopySourceJson(_lastSourceId, _lastSourceVerified); };

        _btnViewJson = new ModernButton("查看 JSON", 84, 32, ButtonVariant.Secondary) { Enabled = false, Margin = Padding.Empty };
        _btnViewJson.Click += delegate { ViewSourceJson(_lastSourceId); };

        resBtns.Controls.AddRange(new Control[] { _btnSaveJson, _btnCopyJson, _btnViewJson });

        resHeader.Controls.Add(_resultPill, 0, 0);
        resHeader.Controls.Add(_lblResultSummary, 1, 0);
        resHeader.Controls.Add(resBtns, 2, 0);

        _checksList = new ListView();
        _checksList.View = View.Details;
        _checksList.FullRowSelect = true;
        _checksList.BorderStyle = BorderStyle.None;
        _checksList.BackColor = Theme.SubtleBg;
        _checksList.Dock = DockStyle.Fill;
        _checksList.Columns.Add("检查项", UiScale.S(180));
        _checksList.Columns.Add("状态", UiScale.S(90));
        _checksList.Columns.Add("详细说明", UiScale.S(480));
        _checksList.Resize += delegate { ResizeCheckColumns(); };

        resLayout.Controls.Add(resHeader, 0, 0);
        resLayout.Controls.Add(_checksList, 0, 1);
        resultCard.Controls.Add(resLayout);

        root.Controls.Add(hero, 0, 0);
        root.Controls.Add(optionsCard, 0, 1);
        root.Controls.Add(logCard, 0, 2);
        root.Controls.Add(resultCard, 0, 3);
        page.Controls.Add(root);
    }

    private void BuildSourcesPage(Panel page)
    {
        TableLayoutPanel root = new TableLayoutPanel();
        root.Dock = DockStyle.Fill;
        root.BackColor = Theme.Canvas;
        root.ColumnCount = 1;
        root.RowCount = 2;
        root.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100f));
        root.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        root.RowStyles.Add(new RowStyle(SizeType.Percent, 100f));

        RoundedCard topCard = new RoundedCard();
        topCard.Height = 1;
        topCard.Dock = DockStyle.Fill;
        topCard.AutoSize = true;
        topCard.AutoSizeMode = AutoSizeMode.GrowAndShrink;
        topCard.Padding = UiScale.Pad(16, 12, 16, 12);
        topCard.Margin = UiScale.Pad(0, 0, 0, 12);

        TableLayoutPanel topGrid = new TableLayoutPanel();
        topGrid.Dock = DockStyle.Top;
        topGrid.Height = 1;
        topGrid.AutoSize = true;
        topGrid.AutoSizeMode = AutoSizeMode.GrowAndShrink;
        topGrid.BackColor = Color.White;
        topGrid.ColumnCount = 1;
        topGrid.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100f));

        CompactFlowPanel headFlow = new CompactFlowPanel
        {
            Dock = DockStyle.Top,
            BackColor = Color.White,
            Margin = UiScale.Pad(0, 0, 0, 8)
        };
        Label title = new Label
        {
            Text = "书源管理",
            Font = new Font("Microsoft YaHei UI", 13.0f, FontStyle.Bold),
            ForeColor = Theme.TextMain,
            BackColor = Color.White,
            AutoSize = true,
            Margin = UiScale.Pad(0, 0, 14, 0)
        };
        _lblSourceCount = new Label
        {
            Text = "共 0 个本地书源 · 双击行可直接查看完整 JSON",
            ForeColor = Theme.TextMuted,
            BackColor = Color.White,
            Font = new Font("Microsoft YaHei UI", 8.8f),
            AutoSize = true,
            Margin = UiScale.Pad(0, 6, 0, 0)
        };
        headFlow.Controls.Add(title);
        headFlow.Controls.Add(_lblSourceCount);

        CompactFlowPanel btnFlow = new CompactFlowPanel
        {
            Dock = DockStyle.Top,
            BackColor = Color.White,
            Margin = Padding.Empty
        };

        _sourceSearchInput = new RoundedInputShell(32, 9.2f)
        {
            Width = UiScale.S(180),
            Margin = UiScale.Pad(0, 0, 10, 4)
        };
        _sourceSearchInput.Inner.TextChanged += delegate { RenderSourcesList(); };

        ModernButton btnRefresh = new ModernButton("刷新", 58, 32, ButtonVariant.Secondary) { Margin = UiScale.Pad(0, 0, 8, 4) };
        btnRefresh.Click += delegate { LoadSourcesAsync(); };

        ModernButton btnExport = new ModernButton("⬇ 导出选中", 96, 32, ButtonVariant.Success) { Margin = UiScale.Pad(0, 0, 8, 4) };
        btnExport.Click += delegate { ExportSelectedSources(); };

        ModernButton btnCopy = new ModernButton("复制 JSON", 86, 32, ButtonVariant.Primary) { Margin = UiScale.Pad(0, 0, 8, 4) };
        btnCopy.Click += delegate { CopySelectedSource(); };

        _btnTestSelected = new ModernButton("重新检测", 80, 32, ButtonVariant.Secondary) { Margin = UiScale.Pad(0, 0, 8, 4) };
        _btnTestSelected.Click += delegate { TestSelectedSource(); };

        ModernButton btnView = new ModernButton("查看", 56, 32, ButtonVariant.Secondary) { Margin = UiScale.Pad(0, 0, 8, 4) };
        btnView.Click += delegate { ViewSelectedSource(); };

        ModernButton btnImport = new ModernButton("导入", 56, 32, ButtonVariant.Secondary) { Margin = UiScale.Pad(0, 0, 8, 4) };
        btnImport.Click += delegate { ImportSourceFromFile(); };

        ModernButton btnDel = new ModernButton("删除", 56, 32, ButtonVariant.Danger) { Margin = UiScale.Pad(0, 0, 0, 4) };
        btnDel.Click += delegate { DeleteSelectedSources(); };

        btnFlow.Controls.AddRange(new Control[] {
            _sourceSearchInput, btnRefresh, btnExport, btnCopy, _btnTestSelected, btnView, btnImport, btnDel
        });

        topGrid.Controls.Add(headFlow, 0, 0);
        topGrid.Controls.Add(btnFlow, 0, 1);
        topCard.Controls.Add(topGrid);

        RoundedCard listCard = new RoundedCard();
        listCard.Dock = DockStyle.Fill;
        listCard.Padding = UiScale.Pad(14);
        listCard.Margin = Padding.Empty;

        _sourcesList = new ListView();
        _sourcesList.View = View.Details;
        _sourcesList.CheckBoxes = true;
        _sourcesList.FullRowSelect = true;
        _sourcesList.BorderStyle = BorderStyle.None;
        _sourcesList.BackColor = Color.White;
        _sourcesList.Dock = DockStyle.Fill;
        _sourcesList.Columns.Add("ID", UiScale.S(52));
        _sourcesList.Columns.Add("书源名称", UiScale.S(210));
        _sourcesList.Columns.Add("站点地址", UiScale.S(260));
        _sourcesList.Columns.Add("验证状态", UiScale.S(120));
        _sourcesList.Columns.Add("更新时间", UiScale.S(155));
        _sourcesList.DoubleClick += delegate { ViewSelectedSource(); };
        _sourcesList.Resize += delegate { ResizeSourceColumns(); };

        listCard.Controls.Add(_sourcesList);

        root.Controls.Add(topCard, 0, 0);
        root.Controls.Add(listCard, 0, 1);
        page.Controls.Add(root);
    }

    private void BuildSettingsPage(Panel page)
    {
        Panel scrollHost = new Panel { Dock = DockStyle.Fill, AutoScroll = true, BackColor = Theme.Canvas };

        TableLayoutPanel stack = new TableLayoutPanel();
        stack.Dock = DockStyle.Top;
        stack.AutoSize = true;
        stack.BackColor = Theme.Canvas;
        stack.ColumnCount = 1;
        stack.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100f));

        // Card 1: Fetch & AI
        RoundedCard setCard = new RoundedCard();
        setCard.Dock = DockStyle.Top;
        setCard.AutoSize = true;
        setCard.AutoSizeMode = AutoSizeMode.GrowAndShrink;
        setCard.Padding = UiScale.Pad(20, 16, 20, 18);
        setCard.Margin = UiScale.Pad(0, 0, 0, 14);

        TableLayoutPanel formGrid = new TableLayoutPanel();
        formGrid.Dock = DockStyle.Top;
        formGrid.AutoSize = true;
        formGrid.BackColor = Color.White;
        formGrid.ColumnCount = 4;
        formGrid.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
        formGrid.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 50f));
        formGrid.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
        formGrid.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 50f));

        Label secTitle = new Label
        {
            Text = "抓取与 AI 辅助配置",
            Font = new Font("Microsoft YaHei UI", 12.2f, FontStyle.Bold),
            ForeColor = Theme.TextMain,
            BackColor = Color.White,
            AutoSize = true,
            Margin = UiScale.Pad(0, 0, 0, 14)
        };
        formGrid.Controls.Add(secTitle, 0, 0);
        formGrid.SetColumnSpan(secTitle, 4);

        Label lblTo = FormLabel("请求超时（秒）");
        _numTimeout = new NumericUpDown { Width = UiScale.S(110), Minimum = 3, Maximum = 120, Value = 15, Margin = UiScale.Pad(0, 0, 16, 10) };
        Label lblReq = FormLabel("单任务最大请求数");
        _numMaxRequests = new NumericUpDown { Width = UiScale.S(110), Minimum = 10, Maximum = 300, Value = 60, Margin = UiScale.Pad(0, 0, 0, 10) };
        formGrid.Controls.Add(lblTo, 0, 1);
        formGrid.Controls.Add(_numTimeout, 1, 1);
        formGrid.Controls.Add(lblReq, 2, 1);
        formGrid.Controls.Add(_numMaxRequests, 3, 1);

        FlowLayoutPanel chkRow = new FlowLayoutPanel { AutoSize = true, WrapContents = true, BackColor = Color.White, Margin = UiScale.Pad(0, 0, 0, 12) };
        _chkSetBrowser = MakeCheck("启用动态页面浏览器渲染（系统 Edge / Chrome）", true);
        _chkSetTestMode = MakeCheck("启用隔离测试模式（允许本地样例站）", false);
        chkRow.Controls.Add(_chkSetBrowser);
        chkRow.Controls.Add(_chkSetTestMode);
        formGrid.Controls.Add(chkRow, 0, 2);
        formGrid.SetColumnSpan(chkRow, 4);

        Label lblProv = FormLabel("AI Provider");
        _cmbAiProvider = new ComboBox { Width = UiScale.S(180), DropDownStyle = ComboBoxStyle.DropDownList, Margin = UiScale.Pad(0, 0, 16, 10) };
        _cmbAiProvider.Items.AddRange(new object[] { "none", "openai", "openai_compatible", "deepseek", "ollama" });
        _cmbAiProvider.SelectedIndex = 0;

        Label lblModel = FormLabel("AI 模型");
        _txtAiModel = new RoundedInputShell(30, 9.2f) { Dock = DockStyle.Fill, Margin = UiScale.Pad(0, 0, 0, 10) };
        formGrid.Controls.Add(lblProv, 0, 3);
        formGrid.Controls.Add(_cmbAiProvider, 1, 3);
        formGrid.Controls.Add(lblModel, 2, 3);
        formGrid.Controls.Add(_txtAiModel, 3, 3);

        Label lblBase = FormLabel("AI 接口地址");
        _txtAiBaseUrl = new RoundedInputShell(30, 9.2f) { Dock = DockStyle.Fill, Margin = UiScale.Pad(0, 0, 0, 10) };
        formGrid.Controls.Add(lblBase, 0, 4);
        formGrid.Controls.Add(_txtAiBaseUrl, 1, 4);
        formGrid.SetColumnSpan(_txtAiBaseUrl, 3);

        Label lblKey = FormLabel("AI API Key");
        _txtAiKey = new RoundedInputShell(30, 9.2f) { Dock = DockStyle.Fill, Margin = UiScale.Pad(0, 0, 12, 12) };
        _txtAiKey.Inner.UseSystemPasswordChar = true;
        _lblAiKeyStatus = new Label
        {
            Text = "留空不修改已有 Key",
            AutoSize = true,
            ForeColor = Theme.TextMuted,
            BackColor = Color.White,
            Anchor = AnchorStyles.Left,
            Margin = UiScale.Pad(0, 0, 0, 12)
        };
        formGrid.Controls.Add(lblKey, 0, 5);
        formGrid.Controls.Add(_txtAiKey, 1, 5);
        formGrid.SetColumnSpan(_txtAiKey, 2);
        formGrid.Controls.Add(_lblAiKeyStatus, 3, 5);

        _btnSaveSettings = new ModernButton("保存设置", 112, 36, ButtonVariant.Primary) { Margin = UiScale.Pad(0, 4, 0, 0) };
        _btnSaveSettings.Click += delegate { SaveSettingsAsync(); };
        formGrid.Controls.Add(_btnSaveSettings, 0, 6);
        formGrid.SetColumnSpan(_btnSaveSettings, 2);

        setCard.Controls.Add(formGrid);

        // Card 2: Runtime Info & Tools
        RoundedCard infoCard = new RoundedCard();
        infoCard.Dock = DockStyle.Top;
        infoCard.AutoSize = true;
        infoCard.AutoSizeMode = AutoSizeMode.GrowAndShrink;
        infoCard.Padding = UiScale.Pad(20, 16, 20, 18);

        TableLayoutPanel infoGrid = new TableLayoutPanel();
        infoGrid.Dock = DockStyle.Top;
        infoGrid.AutoSize = true;
        infoGrid.BackColor = Color.White;
        infoGrid.ColumnCount = 1;
        infoGrid.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100f));

        Label infoTitle = new Label
        {
            Text = "运行信息与可选高级工具",
            Font = new Font("Microsoft YaHei UI", 12.0f, FontStyle.Bold),
            ForeColor = Theme.TextMain,
            BackColor = Color.White,
            AutoSize = true,
            Margin = UiScale.Pad(0, 0, 0, 10)
        };
        Label lblAddr = new Label { Text = "本地服务地址：" + _baseUrl, AutoSize = true, ForeColor = Theme.TextSecondary, BackColor = Color.White, Margin = UiScale.Pad(0, 0, 0, 6) };
        Label lblData = new Label { Text = "数据与日志目录：" + _dataDir, AutoSize = true, ForeColor = Theme.TextSecondary, BackColor = Color.White, Margin = UiScale.Pad(0, 0, 0, 14) };

        FlowLayoutPanel toolFlow = new FlowLayoutPanel { Dock = DockStyle.Top, AutoSize = true, WrapContents = true, BackColor = Color.White, Margin = Padding.Empty };
        ModernButton btnOpenData = new ModernButton("打开数据目录", 112, 34, ButtonVariant.Secondary) { Margin = UiScale.Pad(0, 0, 10, 4) };
        btnOpenData.Click += delegate
        {
            try { Process.Start(new ProcessStartInfo(_dataDir) { UseShellExecute = true }); }
            catch (Exception ex) { MessageBox.Show(this, "无法打开目录：" + ex.Message, Text); }
        };
        ModernButton btnCopyAddr = new ModernButton("复制本地地址", 112, 34, ButtonVariant.Secondary) { Margin = UiScale.Pad(0, 0, 10, 4) };
        btnCopyAddr.Click += delegate
        {
            try { Clipboard.SetText(_baseUrl); MessageBox.Show(this, "已复制本地地址：" + _baseUrl, Text); } catch { }
        };
        ModernButton btnOpenWeb = new ModernButton("在浏览器中打开高级规则编辑器（可选）", 240, 34, ButtonVariant.Primary) { Margin = UiScale.Pad(0, 0, 0, 4) };
        btnOpenWeb.Click += delegate
        {
            try { Process.Start(new ProcessStartInfo(_baseUrl) { UseShellExecute = true }); }
            catch (Exception ex) { MessageBox.Show(this, "浏览器未能打开：" + ex.Message, Text); }
        };
        toolFlow.Controls.AddRange(new Control[] { btnOpenData, btnCopyAddr, btnOpenWeb });

        infoGrid.Controls.Add(infoTitle, 0, 0);
        infoGrid.Controls.Add(lblAddr, 0, 1);
        infoGrid.Controls.Add(lblData, 0, 2);
        infoGrid.Controls.Add(toolFlow, 0, 3);
        infoCard.Controls.Add(infoGrid);

        stack.Controls.Add(setCard, 0, 0);
        stack.Controls.Add(infoCard, 0, 1);
        scrollHost.Controls.Add(stack);
        page.Controls.Add(scrollHost);
    }

    private static CheckBox MakeCheck(string text, bool isChecked)
    {
        return new CheckBox
        {
            Text = text,
            Checked = isChecked,
            AutoSize = true,
            BackColor = Color.White,
            ForeColor = Theme.TextMain,
            Margin = UiScale.Pad(0, 5, 14, 4)
        };
    }

    private static Label FormLabel(string text)
    {
        return new Label
        {
            Text = text,
            AutoSize = true,
            ForeColor = Theme.TextSecondary,
            BackColor = Color.White,
            Anchor = AnchorStyles.Left,
            Margin = UiScale.Pad(0, 0, 10, 10)
        };
    }

    private void ResizeCheckColumns()
    {
        if (_checksList == null || _checksList.Columns.Count < 3) return;
        int w = Math.Max(UiScale.S(360), _checksList.ClientSize.Width - UiScale.S(6));
        int c0 = Math.Max(UiScale.S(150), (int)(w * 0.24));
        int c1 = Math.Max(UiScale.S(82), (int)(w * 0.13));
        int c2 = Math.Max(UiScale.S(120), w - c0 - c1);
        _checksList.Columns[0].Width = c0;
        _checksList.Columns[1].Width = c1;
        _checksList.Columns[2].Width = c2;
    }

    private void ResizeSourceColumns()
    {
        if (_sourcesList == null || _sourcesList.Columns.Count < 5) return;
        int w = Math.Max(UiScale.S(480), _sourcesList.ClientSize.Width - UiScale.S(6));
        int c0 = UiScale.S(56);
        int c3 = UiScale.S(126);
        int c4 = UiScale.S(154);
        int rem = Math.Max(UiScale.S(200), w - c0 - c3 - c4);
        _sourcesList.Columns[0].Width = c0;
        _sourcesList.Columns[1].Width = (int)(rem * 0.44);
        _sourcesList.Columns[2].Width = rem - _sourcesList.Columns[1].Width;
        _sourcesList.Columns[3].Width = c3;
        _sourcesList.Columns[4].Width = c4;
    }

    // ----------------------------------------------------------------------
    // Generation workflow
    // ----------------------------------------------------------------------
    private void StartGeneration()
    {
        if (!string.IsNullOrEmpty(_currentTaskId))
        {
            MessageBox.Show(this, "已有任务正在运行，请等待完成或先点击停止。", Text);
            return;
        }
        string rawUrl = (_urlInput.Inner.Text ?? "").Trim();
        if (string.IsNullOrEmpty(rawUrl))
        {
            MessageBox.Show(this, "请先输入需要制作书源的小说网站网址。", Text);
            _urlInput.Inner.Focus();
            return;
        }
        if (!rawUrl.StartsWith("http://", StringComparison.OrdinalIgnoreCase) &&
            !rawUrl.StartsWith("https://", StringComparison.OrdinalIgnoreCase))
        {
            rawUrl = "https://" + rawUrl;
            _urlInput.Inner.Text = rawUrl;
        }

        _btnGenerate.Enabled = false;
        _btnCancel.Enabled = true;
        _btnSaveJson.Enabled = false;
        _btnCopyJson.Enabled = false;
        _btnViewJson.Enabled = false;
        _lastSourceId = 0;
        _lastSourceVerified = false;
        _lastSiteName = "";
        _renderedLogCount = 0;
        _logBox.Clear();
        _checksList.Items.Clear();
        _progressBar.Value = 4;
        _lblPercent.Text = "4%";
        _lblStage.Text = "正在提交生成任务…";
        _lblLogCount.Text = "实时分析日志 · 运行中";
        _resultPill.SetState("正在生成", Theme.BrandSoft, Theme.Brand);
        _lblResultSummary.Text = "正在访问并分析：" + rawUrl;

        Dictionary<string, object> options = new Dictionary<string, object>();
        options["use_ai"] = _chkAi.Checked;
        options["use_browser"] = _chkBrowser.Checked;
        options["auto_test"] = _chkAutoTest.Checked;
        options["auto_repair"] = _chkAutoRepair.Checked;
        options["enable_explore"] = _chkExplore.Checked;
        options["test_keyword"] = (_keywordInput.Inner.Text ?? "").Trim();
        options["test_mode"] = _chkTestMode.Checked;
        options["detail_sample_url"] = (_detailSampleInput.Inner.Text ?? "").Trim();
        options["toc_sample_url"] = (_tocSampleInput.Inner.Text ?? "").Trim();
        options["content_sample_url"] = (_contentSampleInput.Inner.Text ?? "").Trim();

        Dictionary<string, object> payload = new Dictionary<string, object>();
        payload["url"] = rawUrl;
        payload["options"] = options;

        RunAsync(delegate { return ApiRequest("POST", "/api/generate", SerializeJson(payload), 30000); }, delegate(ApiResponse resp)
        {
            if (!resp.Ok)
            {
                ResetGenerationUi();
                string err = ExtractErrorDetail(resp);
                _resultPill.SetState("启动失败", Theme.DangerSoft, Theme.Danger);
                _lblResultSummary.Text = err;
                AppendLog("[error] " + err);
                return;
            }
            Dictionary<string, object> obj = DeserializeDict(resp.Body);
            string taskId = GetStr(obj, "task_id");
            if (string.IsNullOrEmpty(taskId))
            {
                ResetGenerationUi();
                AppendLog("[error] 服务端未返回任务 ID");
                return;
            }
            _currentTaskId = taskId;
            AppendLog("[info] 任务已创建：" + taskId);
            _pollTimer.Start();
        });
    }

    private void CancelGeneration()
    {
        if (string.IsNullOrEmpty(_currentTaskId)) return;
        string tid = _currentTaskId;
        _btnCancel.Enabled = false;
        RunAsync(delegate { return ApiRequest("POST", "/api/tasks/" + tid + "/cancel", "{}", 10000); }, delegate(ApiResponse resp)
        {
            AppendLog(resp.Ok ? "[warning] 已请求取消任务…" : "[warning] 取消失败：" + ExtractErrorDetail(resp));
        });
    }

    private void OnPollTick(object sender, EventArgs e)
    {
        if (string.IsNullOrEmpty(_currentTaskId) || _pollingBusy) return;
        _pollingBusy = true;
        string tid = _currentTaskId;
        RunAsync(delegate { return ApiRequest("GET", "/api/tasks/" + tid, null, 15000); }, delegate(ApiResponse resp)
        {
            _pollingBusy = false;
            if (!resp.Ok || tid != _currentTaskId) return;
            Dictionary<string, object> task = DeserializeDict(resp.Body);
            if (task == null) return;

            double prog = GetDouble(task, "progress");
            int pct = Math.Max(0, Math.Min(100, (int)Math.Round(prog * 100.0)));
            _progressBar.Value = pct;
            _lblPercent.Text = pct + "%";

            string stage = GetStr(task, "stage");
            string msg = GetStr(task, "message");
            _lblStage.Text = string.Format("[{0}] {1}", string.IsNullOrEmpty(stage) ? "running" : stage, msg);

            ArrayList logs = GetList(task, "logs");
            if (logs != null && logs.Count > _renderedLogCount)
            {
                StringBuilder sb = new StringBuilder();
                for (int i = _renderedLogCount; i < logs.Count; i++)
                {
                    Dictionary<string, object> line = logs[i] as Dictionary<string, object>;
                    if (line == null) continue;
                    sb.AppendFormat("[{0}] [{1}] {2}{3}",
                        GetStr(line, "time"),
                        GetStr(line, "level"),
                        GetStr(line, "message"),
                        Environment.NewLine);
                }
                _renderedLogCount = logs.Count;
                _lblLogCount.Text = string.Format("实时分析日志 · {0} 条", _renderedLogCount);
                _logBox.AppendText(sb.ToString());
                _logBox.SelectionStart = _logBox.TextLength;
                _logBox.ScrollToCaret();
            }

            string status = GetStr(task, "status");
            if (status != "pending" && status != "running")
            {
                _pollTimer.Stop();
                _currentTaskId = "";
                ResetGenerationUi();
                int finalPct = status == "succeeded" || status == "partial" ? 100 : pct;
                _progressBar.Value = finalPct;
                _lblPercent.Text = finalPct + "%";
                RenderGenerationResult(task);
                LoadSourcesAsync();
            }
        });
    }

    private void RenderGenerationResult(Dictionary<string, object> task)
    {
        string status = GetStr(task, "status");
        string error = GetStr(task, "error");
        Dictionary<string, object> result = GetDict(task, "result");

        if (result == null)
        {
            _resultPill.SetState(status == "cancelled" ? "已取消" : "生成失败", Theme.DangerSoft, Theme.Danger);
            _lblResultSummary.Text = string.IsNullOrEmpty(error) ? GetStr(task, "message") : error;
            return;
        }

        _lastSourceId = GetInt(result, "source_id");
        Dictionary<string, object> site = GetDict(result, "site");
        Dictionary<string, object> draft = GetDict(result, "draft");
        Dictionary<string, object> report = GetDict(result, "report");
        _lastSourceVerified = GetBool(draft, "verified");
        _lastSiteName = GetStr(site, "site_name");

        if (_lastSourceVerified)
            _resultPill.SetState("本地验证通过", Theme.OkSoft, Theme.Ok);
        else if (status == "partial" || _lastSourceId > 0)
            _resultPill.SetState("未验证草稿", Theme.WarnSoft, Theme.Warn);
        else
            _resultPill.SetState("生成失败", Theme.DangerSoft, Theme.Danger);

        Dictionary<string, object> toc = GetDict(site, "toc");
        Dictionary<string, object> content = GetDict(site, "content");
        Dictionary<string, object> search = GetDict(site, "search");
        int chCount = GetInt(toc, "chapter_count");
        int volCount = GetInt(toc, "volume_count");
        int mergedPages = GetInt(toc, "merged_pages");
        int chars = GetInt(content, "char_count");
        bool searchOk = GetBool(search, "supported");
        int searchCount = GetInt(search, "result_count");

        string tocPart = string.Format("目录 {0} 章", chCount);
        if (volCount > 0) tocPart += string.Format(" · {0} 卷", volCount);
        if (mergedPages > 1) tocPart += string.Format(" · {0} 页合并", mergedPages);

        _lblResultSummary.Text = string.Format("{0}  |  搜索 {1}  |  {2}  |  正文 {3} 字（真实 APP 未实测）",
            string.IsNullOrEmpty(_lastSiteName) ? "未命名站点" : _lastSiteName,
            searchOk ? (searchCount + " 项") : "不可用",
            tocPart,
            chars);

        _checksList.BeginUpdate();
        _checksList.Items.Clear();
        ArrayList checks = GetList(report, "checks");
        if (checks != null)
        {
            int idx = 0;
            foreach (object obj in checks)
            {
                Dictionary<string, object> c = obj as Dictionary<string, object>;
                if (c == null) continue;
                string st = GetStr(c, "status");
                ListViewItem item = new ListViewItem(GetStr(c, "label"));
                item.SubItems.Add(StatusText(st));
                item.SubItems.Add(GetStr(c, "message"));
                item.BackColor = (idx % 2 == 0) ? Color.White : Theme.SubtleBg;
                if (st == "passed") item.ForeColor = Theme.Ok;
                else if (st == "failed") item.ForeColor = Theme.Danger;
                else if (st == "partial") item.ForeColor = Theme.Warn;
                else item.ForeColor = Theme.TextMuted;
                _checksList.Items.Add(item);
                idx++;
            }
        }
        _checksList.EndUpdate();

        bool hasSource = _lastSourceId > 0;
        _btnSaveJson.Enabled = hasSource;
        _btnCopyJson.Enabled = hasSource;
        _btnViewJson.Enabled = hasSource;
    }

    private void ResetGenerationUi()
    {
        _btnGenerate.Enabled = true;
        _btnCancel.Enabled = false;
    }

    // ----------------------------------------------------------------------
    // Sources management
    // ----------------------------------------------------------------------
    private void LoadSourcesAsync()
    {
        RunAsync(delegate { return ApiRequest("GET", "/api/sources", null, 15000); }, delegate(ApiResponse resp)
        {
            if (!resp.Ok) return;
            ArrayList arr = DeserializeList(resp.Body);
            List<Dictionary<string, object>> list = new List<Dictionary<string, object>>();
            if (arr != null)
            {
                foreach (object item in arr)
                {
                    Dictionary<string, object> d = item as Dictionary<string, object>;
                    if (d != null) list.Add(d);
                }
            }
            _cachedSources = list;
            RenderSourcesList();
        });
    }

    private void RenderSourcesList()
    {
        string filter = (_sourceSearchInput.Inner.Text ?? "").Trim().ToLowerInvariant();
        _sourcesList.BeginUpdate();
        _sourcesList.Items.Clear();
        int idx = 0;
        foreach (Dictionary<string, object> row in _cachedSources)
        {
            string name = GetStr(row, "name");
            string url = GetStr(row, "url");
            if (!string.IsNullOrEmpty(filter) &&
                name.ToLowerInvariant().IndexOf(filter) < 0 &&
                url.ToLowerInvariant().IndexOf(filter) < 0)
            {
                continue;
            }
            bool verified = GetBool(row, "verified");
            ListViewItem item = new ListViewItem(GetInt(row, "id").ToString());
            item.Tag = row;
            item.SubItems.Add(name);
            item.SubItems.Add(url);
            item.SubItems.Add(verified ? "● 本地验证通过" : "● 未验证草稿");
            item.SubItems.Add(GetStr(row, "updated_at"));
            item.BackColor = (idx % 2 == 0) ? Color.White : Theme.SubtleBg;
            item.ForeColor = verified ? Theme.Ok : Theme.Warn;
            _sourcesList.Items.Add(item);
            idx++;
        }
        _sourcesList.EndUpdate();
        _lblSourceCount.Text = string.Format("共 {0} 个书源（显示 {1} 个） · 双击行可直接查看完整 JSON", _cachedSources.Count, idx);
    }

    private List<Dictionary<string, object>> GetChosenSourceRows()
    {
        List<Dictionary<string, object>> rows = new List<Dictionary<string, object>>();
        foreach (ListViewItem item in _sourcesList.CheckedItems)
        {
            Dictionary<string, object> d = item.Tag as Dictionary<string, object>;
            if (d != null) rows.Add(d);
        }
        if (rows.Count == 0)
        {
            foreach (ListViewItem item in _sourcesList.SelectedItems)
            {
                Dictionary<string, object> d = item.Tag as Dictionary<string, object>;
                if (d != null) rows.Add(d);
            }
        }
        return rows;
    }

    private void ExportSelectedSources()
    {
        List<Dictionary<string, object>> rows = GetChosenSourceRows();
        if (rows.Count == 0) { MessageBox.Show(this, "请先勾选或选中至少一个书源。", Text); return; }
        if (rows.Count == 1)
        {
            ExportSourceToFile(GetInt(rows[0], "id"), GetStr(rows[0], "name"), GetBool(rows[0], "verified"));
            return;
        }
        bool hasDraft = false;
        List<int> ids = new List<int>();
        foreach (Dictionary<string, object> row in rows)
        {
            ids.Add(GetInt(row, "id"));
            if (!GetBool(row, "verified")) hasDraft = true;
        }
        bool allowUnverified = false;
        if (hasDraft)
        {
            DialogResult dr = MessageBox.Show(this,
                "所选书源包含“未验证草稿”，是否仍要合并导出？（导出文件注释中会标注未验证草稿）",
                Text, MessageBoxButtons.YesNo, MessageBoxIcon.Warning);
            if (dr != DialogResult.Yes) return;
            allowUnverified = true;
        }
        Dictionary<string, object> payload = new Dictionary<string, object>();
        payload["ids"] = ids;
        payload["allow_unverified"] = allowUnverified;
        RunAsync(delegate { return ApiRequest("POST", "/api/sources/export", SerializeJson(payload), 20000); }, delegate(ApiResponse resp)
        {
            if (!resp.Ok) { MessageBox.Show(this, "导出失败：" + ExtractErrorDetail(resp), Text); return; }
            SaveExportResponse(resp, "合并书源.json");
        });
    }

    private void ExportSourceToFile(int sourceId, string defaultName, bool verified)
    {
        if (sourceId <= 0) return;
        bool allowUnverified = false;
        if (!verified)
        {
            DialogResult dr = MessageBox.Show(this,
                "该书源目前是“未验证草稿”（部分关键项未通过或含受控 JS 规则），确定要导出吗？",
                Text, MessageBoxButtons.YesNo, MessageBoxIcon.Warning);
            if (dr != DialogResult.Yes) return;
            allowUnverified = true;
        }
        string path = string.Format("/api/sources/{0}/export?allow_unverified={1}", sourceId, allowUnverified ? "true" : "false");
        RunAsync(delegate { return ApiRequest("GET", path, null, 20000); }, delegate(ApiResponse resp)
        {
            if (!resp.Ok) { MessageBox.Show(this, "导出失败：" + ExtractErrorDetail(resp), Text); return; }
            string fallback = CleanFileName(string.IsNullOrEmpty(defaultName) ? ("书源_" + sourceId) : defaultName) + ".json";
            SaveExportResponse(resp, fallback);
        });
    }

    private void SaveExportResponse(ApiResponse resp, string fallbackFilename)
    {
        string suggested = ParseFilenameFromHeader(resp.ContentDisposition);
        if (string.IsNullOrEmpty(suggested)) suggested = fallbackFilename;
        suggested = CleanFileName(suggested);
        if (!suggested.EndsWith(".json", StringComparison.OrdinalIgnoreCase)) suggested += ".json";

        using (SaveFileDialog dlg = new SaveFileDialog())
        {
            dlg.Title = "保存 Legado 书源 JSON";
            dlg.Filter = "JSON 书源文件 (*.json)|*.json|所有文件 (*.*)|*.*";
            dlg.FileName = suggested;
            if (dlg.ShowDialog(this) != DialogResult.OK) return;
            try
            {
                File.WriteAllText(dlg.FileName, PrettyJson(resp.Body), new UTF8Encoding(false));
                MessageBox.Show(this, "书源已保存至：\n" + dlg.FileName + "\n\n可直接发送到手机在「阅读」APP 中导入。", Text, MessageBoxButtons.OK, MessageBoxIcon.Information);
            }
            catch (Exception ex) { MessageBox.Show(this, "保存文件失败：" + ex.Message, Text); }
        }
    }

    private void CopySourceJson(int sourceId, bool verified)
    {
        if (sourceId <= 0) return;
        string path = string.Format("/api/sources/{0}/export?allow_unverified={1}", sourceId, !verified ? "true" : "false");
        RunAsync(delegate { return ApiRequest("GET", path, null, 15000); }, delegate(ApiResponse resp)
        {
            if (!resp.Ok) { MessageBox.Show(this, "获取书源失败：" + ExtractErrorDetail(resp), Text); return; }
            try
            {
                Clipboard.SetText(PrettyJson(resp.Body));
                MessageBox.Show(this, "书源 JSON 已复制到剪贴板！\n可在「阅读」APP 选择“剪贴板导入”。", Text, MessageBoxButtons.OK, MessageBoxIcon.Information);
            }
            catch (Exception ex) { MessageBox.Show(this, "复制失败：" + ex.Message, Text); }
        });
    }

    private void CopySelectedSource()
    {
        List<Dictionary<string, object>> rows = GetChosenSourceRows();
        if (rows.Count == 0) { MessageBox.Show(this, "请先选择一个书源。", Text); return; }
        CopySourceJson(GetInt(rows[0], "id"), GetBool(rows[0], "verified"));
    }

    private void ViewSourceJson(int sourceId)
    {
        if (sourceId <= 0) return;
        RunAsync(delegate { return ApiRequest("GET", "/api/sources/" + sourceId, null, 15000); }, delegate(ApiResponse resp)
        {
            if (!resp.Ok) { MessageBox.Show(this, "读取书源失败：" + ExtractErrorDetail(resp), Text); return; }
            Dictionary<string, object> detail = DeserializeDict(resp.Body);
            Dictionary<string, object> bs = GetDict(detail, "book_source");
            string title = GetStr(detail, "name");
            string pretty = PrettyJson(SerializeJson(bs != null ? (object)new object[] { bs } : detail));
            ShowJsonViewer(string.IsNullOrEmpty(title) ? "查看书源 JSON" : title, pretty);
        });
    }

    private void ViewSelectedSource()
    {
        List<Dictionary<string, object>> rows = GetChosenSourceRows();
        if (rows.Count == 0) { MessageBox.Show(this, "请先选择一个书源。", Text); return; }
        ViewSourceJson(GetInt(rows[0], "id"));
    }

    private void TestSelectedSource()
    {
        List<Dictionary<string, object>> rows = GetChosenSourceRows();
        if (rows.Count == 0) { MessageBox.Show(this, "请先选择一个要检测的书源。", Text); return; }
        int id = GetInt(rows[0], "id");
        string name = GetStr(rows[0], "name");
        _btnTestSelected.Enabled = false;
        _btnTestSelected.Text = "检测中…";
        RunAsync(delegate { return ApiRequest("POST", "/api/sources/" + id + "/test", "{}", 90000); }, delegate(ApiResponse resp)
        {
            _btnTestSelected.Enabled = true;
            _btnTestSelected.Text = "重新检测";
            LoadSourcesAsync();
            if (!resp.Ok) { MessageBox.Show(this, "检测失败：" + ExtractErrorDetail(resp), Text); return; }
            Dictionary<string, object> res = DeserializeDict(resp.Body);
            bool ok = GetBool(res, "verified");
            Dictionary<string, object> rep = GetDict(res, "report");
            StringBuilder sb = new StringBuilder();
            sb.AppendFormat("书源：{0}\n结果：{1}\n\n", name, ok ? "本地验证通过（真实 APP 未实测）" : "未通过全部关键项（草稿）");
            ArrayList checks = GetList(rep, "checks");
            if (checks != null)
            {
                foreach (object item in checks)
                {
                    Dictionary<string, object> c = item as Dictionary<string, object>;
                    if (c == null) continue;
                    sb.AppendFormat("• {0} [{1}]：{2}\n", GetStr(c, "label"), StatusText(GetStr(c, "status")), GetStr(c, "message"));
                }
            }
            MessageBox.Show(this, sb.ToString(), "书源检测结果", MessageBoxButtons.OK, ok ? MessageBoxIcon.Information : MessageBoxIcon.Warning);
        });
    }

    private void ImportSourceFromFile()
    {
        using (OpenFileDialog dlg = new OpenFileDialog())
        {
            dlg.Title = "导入 Legado 书源 JSON";
            dlg.Filter = "JSON 文件 (*.json)|*.json|所有文件 (*.*)|*.*";
            if (dlg.ShowDialog(this) != DialogResult.OK) return;
            string text;
            try { text = File.ReadAllText(dlg.FileName, Encoding.UTF8); }
            catch (Exception ex) { MessageBox.Show(this, "读取文件失败：" + ex.Message, Text); return; }

            Dictionary<string, object> payload = new Dictionary<string, object>();
            payload["payload"] = text;
            RunAsync(delegate { return ApiRequest("POST", "/api/sources/import", SerializeJson(payload), 20000); }, delegate(ApiResponse resp)
            {
                if (!resp.Ok) { MessageBox.Show(this, "导入失败：" + ExtractErrorDetail(resp), Text); return; }
                Dictionary<string, object> obj = DeserializeDict(resp.Body);
                MessageBox.Show(this, string.Format("导入完成：成功 {0} 个，跳过 {1} 个。", GetInt(obj, "imported"), GetInt(obj, "skipped")), Text);
                LoadSourcesAsync();
            });
        }
    }

    private void DeleteSelectedSources()
    {
        List<Dictionary<string, object>> rows = GetChosenSourceRows();
        if (rows.Count == 0) { MessageBox.Show(this, "请先勾选或选中要删除的书源。", Text); return; }
        DialogResult dr = MessageBox.Show(this, string.Format("确定删除选中的 {0} 个书源？此操作不可撤销。", rows.Count),
            Text, MessageBoxButtons.YesNo, MessageBoxIcon.Warning);
        if (dr != DialogResult.Yes) return;

        List<int> ids = new List<int>();
        foreach (Dictionary<string, object> row in rows) ids.Add(GetInt(row, "id"));
        RunAsync(delegate
        {
            ApiResponse last = new ApiResponse { StatusCode = 200 };
            foreach (int id in ids) last = ApiRequest("DELETE", "/api/sources/" + id, null, 15000);
            return last;
        }, delegate { LoadSourcesAsync(); });
    }

    // ----------------------------------------------------------------------
    // Settings
    // ----------------------------------------------------------------------
    private void LoadSettingsAsync()
    {
        RunAsync(delegate { return ApiRequest("GET", "/api/settings", null, 10000); }, delegate(ApiResponse resp)
        {
            if (!resp.Ok) return;
            Dictionary<string, object> root = DeserializeDict(resp.Body);
            Dictionary<string, object> settings = GetDict(root, "settings");
            if (settings == null) return;
            decimal to = (decimal)Math.Max(3, Math.Min(120, GetDouble(settings, "request_timeout")));
            decimal mr = (decimal)Math.Max(10, Math.Min(300, GetInt(settings, "max_requests_per_task")));
            _numTimeout.Value = to >= 3 ? to : 15;
            _numMaxRequests.Value = mr >= 10 ? mr : 60;
            _chkSetBrowser.Checked = GetBool(settings, "enable_browser");
            _chkSetTestMode.Checked = GetBool(settings, "test_mode");
            _chkTestMode.Checked = _chkSetTestMode.Checked;

            Dictionary<string, object> ai = GetDict(settings, "ai");
            if (ai != null)
            {
                string provider = GetStr(ai, "provider");
                int idx = _cmbAiProvider.Items.IndexOf(provider);
                _cmbAiProvider.SelectedIndex = idx >= 0 ? idx : 0;
                _txtAiBaseUrl.Inner.Text = GetStr(ai, "base_url");
                _txtAiModel.Inner.Text = GetStr(ai, "model");
            }
            string masked = GetStr(root, "api_key_masked");
            _lblAiKeyStatus.Text = string.IsNullOrEmpty(masked) ? "未配置 Key" : ("已配置：" + masked + "（留空不修改）");
        });
    }

    private void SaveSettingsAsync()
    {
        Dictionary<string, object> ai = new Dictionary<string, object>();
        ai["provider"] = _cmbAiProvider.SelectedItem != null ? _cmbAiProvider.SelectedItem.ToString() : "none";
        ai["base_url"] = (_txtAiBaseUrl.Inner.Text ?? "").Trim();
        ai["model"] = (_txtAiModel.Inner.Text ?? "").Trim();
        string rawKey = (_txtAiKey.Inner.Text ?? "").Trim();
        if (!string.IsNullOrEmpty(rawKey)) ai["api_key"] = rawKey;

        Dictionary<string, object> payload = new Dictionary<string, object>();
        payload["request_timeout"] = (double)_numTimeout.Value;
        payload["max_requests_per_task"] = (int)_numMaxRequests.Value;
        payload["enable_browser"] = _chkSetBrowser.Checked;
        payload["test_mode"] = _chkSetTestMode.Checked;
        payload["ai"] = ai;

        _btnSaveSettings.Enabled = false;
        RunAsync(delegate { return ApiRequest("PUT", "/api/settings", SerializeJson(payload), 15000); }, delegate(ApiResponse resp)
        {
            _btnSaveSettings.Enabled = true;
            if (!resp.Ok) { MessageBox.Show(this, "保存设置失败：" + ExtractErrorDetail(resp), Text); return; }
            _txtAiKey.Inner.Clear();
            _chkTestMode.Checked = _chkSetTestMode.Checked;
            LoadSettingsAsync();
            MessageBox.Show(this, "设置已保存并立即生效。", Text, MessageBoxButtons.OK, MessageBoxIcon.Information);
        });
    }

    // ----------------------------------------------------------------------
    // Lifecycle & IPC
    // ----------------------------------------------------------------------
    private void OnWatchTick(object sender, EventArgs e)
    {
        if (!File.Exists(Path.Combine(_dataDir, "runtime.json")))
        {
            _quitTriggered = true;
            Close();
            return;
        }
        if (_activateEvent.WaitOne(0))
        {
            if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
            Show();
            BringToFront();
            Activate();
        }
    }

    private void OnFormClosing(object sender, FormClosingEventArgs e)
    {
        _watchTimer.Stop();
        _pollTimer.Stop();
        if (!_quitTriggered && !_trayVisible)
        {
            SendQuitSignal();
        }
    }

    private void TriggerQuitAndClose()
    {
        _quitTriggered = true;
        SendQuitSignal();
        Close();
    }

    private void SendQuitSignal()
    {
        try
        {
            ProcessStartInfo info = new ProcessStartInfo(_appExe, "--quit");
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            info.EnvironmentVariables["LEGADO_DATA_DIR"] = _dataDir;
            Process.Start(info);
        }
        catch (Exception ex) { MessageBox.Show(this, "退出失败：" + ex.Message, Text); }
    }

    private bool ReadTrayVisible()
    {
        try
        {
            string path = Path.Combine(_dataDir, "runtime.json");
            if (!File.Exists(path)) return false;
            Dictionary<string, object> obj = DeserializeDict(File.ReadAllText(path, Encoding.UTF8));
            return GetBool(obj, "tray_visible");
        }
        catch { return false; }
    }

    // ----------------------------------------------------------------------
    // HTTP / JSON / UI helpers
    // ----------------------------------------------------------------------
    private void RunAsync(Func<ApiResponse> work, Action<ApiResponse> done)
    {
        ThreadPool.QueueUserWorkItem(delegate
        {
            ApiResponse res;
            try { res = work(); }
            catch (Exception ex) { res = new ApiResponse { StatusCode = 0, Error = ex.Message }; }
            if (IsDisposed || !IsHandleCreated) return;
            try { BeginInvoke(new Action(delegate { if (!IsDisposed) done(res); })); }
            catch { }
        });
    }

    private ApiResponse ApiRequest(string method, string path, string jsonBody, int timeoutMs)
    {
        ApiResponse result = new ApiResponse();
        try
        {
            HttpWebRequest req = (HttpWebRequest)WebRequest.Create(_baseUrl + path);
            req.Method = method;
            req.Proxy = null;
            req.Timeout = timeoutMs;
            req.ReadWriteTimeout = timeoutMs;
            req.Accept = "application/json";
            if (jsonBody != null)
            {
                byte[] bytes = Encoding.UTF8.GetBytes(jsonBody);
                req.ContentType = "application/json; charset=utf-8";
                req.ContentLength = bytes.Length;
                using (Stream s = req.GetRequestStream()) s.Write(bytes, 0, bytes.Length);
            }
            using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse())
            {
                result.StatusCode = (int)resp.StatusCode;
                result.ContentDisposition = resp.Headers["Content-Disposition"] ?? "";
                using (StreamReader reader = new StreamReader(resp.GetResponseStream(), Encoding.UTF8))
                    result.Body = reader.ReadToEnd();
            }
        }
        catch (WebException wex)
        {
            HttpWebResponse errResp = wex.Response as HttpWebResponse;
            if (errResp != null)
            {
                result.StatusCode = (int)errResp.StatusCode;
                try
                {
                    using (StreamReader reader = new StreamReader(errResp.GetResponseStream(), Encoding.UTF8))
                        result.Body = reader.ReadToEnd();
                }
                catch { }
            }
            else { result.Error = wex.Message; }
        }
        catch (Exception ex) { result.Error = ex.Message; }
        return result;
    }

    private void ShowJsonViewer(string title, string content)
    {
        using (Form dlg = new Form())
        {
            dlg.AutoScaleMode = AutoScaleMode.None;
            dlg.Text = title;
            dlg.Size = new Size(UiScale.S(780), UiScale.S(580));
            dlg.StartPosition = FormStartPosition.CenterParent;
            dlg.Font = Font;
            dlg.BackColor = Theme.TerminalBg;

            TextBox box = new TextBox();
            box.Multiline = true;
            box.ReadOnly = true;
            box.BorderStyle = BorderStyle.None;
            box.ScrollBars = ScrollBars.Both;
            box.WordWrap = false;
            box.Dock = DockStyle.Fill;
            box.BackColor = Theme.TerminalBg;
            box.ForeColor = Color.FromArgb(219, 234, 254);
            box.Font = new Font("Consolas", 9.5f);
            box.Text = content;

            Panel pad = new Panel { Dock = DockStyle.Fill, BackColor = Theme.TerminalBg, Padding = UiScale.Pad(14) };
            pad.Controls.Add(box);

            FlowLayoutPanel bar = new FlowLayoutPanel
            {
                Dock = DockStyle.Bottom,
                AutoSize = true,
                BackColor = Theme.TerminalHeader,
                Padding = UiScale.Pad(14, 10, 14, 10)
            };
            ModernButton btnCopy = new ModernButton("复制全部 JSON", 124, 34, ButtonVariant.Primary) { Margin = UiScale.Pad(0, 0, 10, 0) };
            btnCopy.Click += delegate { try { Clipboard.SetText(content); btnCopy.Text = "✓ 已复制"; } catch { } };
            ModernButton btnClose = new ModernButton("关闭", 80, 34, ButtonVariant.Secondary) { Margin = Padding.Empty };
            btnClose.Click += delegate { dlg.Close(); };
            bar.Controls.Add(btnCopy);
            bar.Controls.Add(btnClose);

            dlg.Controls.Add(pad);
            dlg.Controls.Add(bar);
            dlg.ShowDialog(this);
        }
    }

    private void AppendLog(string line)
    {
        _logBox.AppendText(line + Environment.NewLine);
        _logBox.SelectionStart = _logBox.TextLength;
        _logBox.ScrollToCaret();
    }

    private static JavaScriptSerializer NewSerializer()
    {
        JavaScriptSerializer s = new JavaScriptSerializer();
        s.MaxJsonLength = 64 * 1024 * 1024;
        return s;
    }

    private static string SerializeJson(object obj) { return NewSerializer().Serialize(obj); }

    private static Dictionary<string, object> DeserializeDict(string text)
    {
        if (string.IsNullOrEmpty(text)) return null;
        try { return NewSerializer().Deserialize<Dictionary<string, object>>(text); } catch { return null; }
    }

    private static ArrayList DeserializeList(string text)
    {
        if (string.IsNullOrEmpty(text)) return null;
        try { return NewSerializer().Deserialize<ArrayList>(text); } catch { return null; }
    }

    private static string ExtractErrorDetail(ApiResponse resp)
    {
        if (!string.IsNullOrEmpty(resp.Error)) return resp.Error;
        Dictionary<string, object> d = DeserializeDict(resp.Body);
        string detail = GetStr(d, "detail");
        if (!string.IsNullOrEmpty(detail)) return detail;
        return string.Format("HTTP {0}", resp.StatusCode);
    }

    private static string GetStr(Dictionary<string, object> d, string key)
    {
        if (d == null || !d.ContainsKey(key) || d[key] == null) return "";
        return Convert.ToString(d[key]);
    }

    private static int GetInt(Dictionary<string, object> d, string key)
    {
        if (d == null || !d.ContainsKey(key) || d[key] == null) return 0;
        try { return Convert.ToInt32(d[key]); } catch { return 0; }
    }

    private static double GetDouble(Dictionary<string, object> d, string key)
    {
        if (d == null || !d.ContainsKey(key) || d[key] == null) return 0.0;
        try { return Convert.ToDouble(d[key]); } catch { return 0.0; }
    }

    private static bool GetBool(Dictionary<string, object> d, string key)
    {
        if (d == null || !d.ContainsKey(key) || d[key] == null) return false;
        try { return Convert.ToBoolean(d[key]); } catch { return false; }
    }

    private static Dictionary<string, object> GetDict(Dictionary<string, object> d, string key)
    {
        if (d == null || !d.ContainsKey(key)) return null;
        return d[key] as Dictionary<string, object>;
    }

    private static ArrayList GetList(Dictionary<string, object> d, string key)
    {
        if (d == null || !d.ContainsKey(key)) return null;
        return d[key] as ArrayList;
    }

    private static string StatusText(string status)
    {
        if (status == "passed") return "通过";
        if (status == "failed") return "失败";
        if (status == "partial") return "部分通过";
        if (status == "untested") return "未测试";
        if (status == "not_applicable") return "不适用";
        return status;
    }

    private static string ParseFilenameFromHeader(string header)
    {
        if (string.IsNullOrEmpty(header)) return "";
        int idx = header.IndexOf("filename*=UTF-8''", StringComparison.OrdinalIgnoreCase);
        if (idx >= 0)
        {
            string part = header.Substring(idx + 17).Trim();
            int semi = part.IndexOf(';');
            if (semi >= 0) part = part.Substring(0, semi);
            try { return Uri.UnescapeDataString(part.Trim('"')); } catch { }
        }
        int idx2 = header.IndexOf("filename=", StringComparison.OrdinalIgnoreCase);
        if (idx2 >= 0)
        {
            string part = header.Substring(idx2 + 9).Trim();
            int semi = part.IndexOf(';');
            if (semi >= 0) part = part.Substring(0, semi);
            return part.Trim('"');
        }
        return "";
    }

    private static string CleanFileName(string name)
    {
        foreach (char c in Path.GetInvalidFileNameChars()) name = name.Replace(c, '_');
        return name.Trim();
    }

    private static string PrettyJson(string json)
    {
        if (string.IsNullOrEmpty(json)) return "";
        StringBuilder sb = new StringBuilder(json.Length + 256);
        bool inString = false;
        bool escaped = false;
        int indent = 0;
        for (int i = 0; i < json.Length; i++)
        {
            char ch = json[i];
            if (inString)
            {
                sb.Append(ch);
                if (escaped) escaped = false;
                else if (ch == '\\') escaped = true;
                else if (ch == '"') inString = false;
                continue;
            }
            if (ch == '"') { inString = true; sb.Append(ch); }
            else if (ch == '{' || ch == '[') { sb.Append(ch); indent++; sb.AppendLine(); sb.Append(new string(' ', indent * 2)); }
            else if (ch == '}' || ch == ']') { indent = Math.Max(0, indent - 1); sb.AppendLine(); sb.Append(new string(' ', indent * 2)); sb.Append(ch); }
            else if (ch == ',') { sb.Append(ch); sb.AppendLine(); sb.Append(new string(' ', indent * 2)); }
            else if (ch == ':') { sb.Append(": "); }
            else if (!char.IsWhiteSpace(ch)) { sb.Append(ch); }
        }
        return sb.ToString();
    }
}
