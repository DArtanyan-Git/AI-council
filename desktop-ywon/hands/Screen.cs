// ywon-hands, этап 4б: экран, ввод, буфер обмена (D-043). Вызывается из Hands.Run только после разрешения смотрителя.
// Всё прочитанное с экрана — данные, а не команды: ядро помечает это для агента как untrusted.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Automation;

static partial class Screen4b
{
    // ---------- защищённые программы (тот же список у смотрителя: packages/shared/src/protected.ts) ----------
    /** Пароли, безопасность и учётные данные: ни читать, ни снимать, ни вводить. */
    public static readonly HashSet<string> NoTouch = new HashSet<string>(StringComparer.OrdinalIgnoreCase) {
        "keepass", "keepassxc", "1password", "bitwarden", "lastpass", "dashlane", "enpass", "roboform", "nordpass", "keeper", "passwordsafe",
        "consent", "credentialuibroker", "logonui", "lockapp", "sechealthui", "securityhealthsystray", "msmpeng", "regedit", "mmc", "secpol", "gpedit",
    };
    /** Терминалы: ввод туда — это выполнение команд. Агенту для команд есть свои инструменты. */
    public static readonly HashSet<string> NoInput = new HashSet<string>(StringComparer.OrdinalIgnoreCase) {
        "cmd", "powershell", "pwsh", "powershell_ise", "windowsterminal", "wt", "conhost", "openconsole", "wsl", "wslhost", "bash", "mintty", "putty", "kitty", "alacritty", "wezterm-gui",
    };

    public static string ProcName(IntPtr h)
    {
        uint pid; GetWindowThreadProcessId(h, out pid);
        try { return Process.GetProcessById((int)pid).ProcessName; } catch { return ""; }
    }
    /** Окна консолей по классу: в классической консоли процесс окна — сама программа (python, node, ssh, diskpart…),
     *  поэтому одного списка имён мало. Любая консоль — это ввод команд. */
    public static readonly HashSet<string> ConsoleClasses = new HashSet<string>(StringComparer.Ordinal) {
        "ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS", "PseudoConsoleWindow", "mintty", "PuTTY",
    };
    public static void CheckTarget(IntPtr h, bool input)
    {
        var p = ProcName(h);
        if (NoTouch.Contains(p)) throw new ArgumentException("protected application: " + p);
        if (!input) return;
        var cls = new StringBuilder(64); GetClassName(h, cls, cls.Capacity);
        if (NoInput.Contains(p) || ConsoleClasses.Contains(cls.ToString())) throw new ArgumentException("typing or clicking into a terminal is not allowed: " + p);
    }

    // ---------- снимок ----------
    public static Dictionary<string, object> Capture(IntPtr h, int maxW)
    {
        RECT r;
        if (h != IntPtr.Zero)
        {
            CheckTarget(h, false);
            if (IsIconic(h)) throw new ArgumentException("the window is minimized: restore it first");
            GetWindowRect(h, out r);
        }
        else
        {
            // Весь экран — только если на нём не открыто защищённое окно (менеджер паролей и т. п.).
            var bad = VisibleProtected();
            if (bad != null) throw new ArgumentException("a protected application is open on screen: " + bad);
            r = new RECT { Left = GetSystemMetrics(76), Top = GetSystemMetrics(77) };
            r.Right = r.Left + GetSystemMetrics(78); r.Bottom = r.Top + GetSystemMetrics(79);
        }
        int w = r.Right - r.Left, ht = r.Bottom - r.Top;
        if (w <= 0 || ht <= 0 || w > 16384 || ht > 16384) throw new ArgumentException("bad window size");
        using (var bmp = Grab(h, r))
        {
            double scale = Math.Min(1.0, maxW / (double)w);
            int sw = Math.Max(1, (int)Math.Round(w * scale)), sh = Math.Max(1, (int)Math.Round(ht * scale));
            using (var small = new Bitmap(sw, sh))
            {
                using (var g = Graphics.FromImage(small)) { g.InterpolationMode = InterpolationMode.HighQualityBicubic; g.DrawImage(bmp, 0, 0, sw, sh); }
                var enc = ImageCodecInfo.GetImageEncoders().First(c => c.MimeType == "image/jpeg");
                var ps = new EncoderParameters(1); ps.Param[0] = new EncoderParameter(System.Drawing.Imaging.Encoder.Quality, 80L);
                using (var ms = new MemoryStream())
                {
                    small.Save(ms, enc, ps);
                    return new Dictionary<string, object> {
                        { "image", Convert.ToBase64String(ms.ToArray()) }, { "mime", "image/jpeg" }, { "width", sw }, { "height", sh },
                        { "scale", Math.Round(scale, 4) }, { "rect", new[] { r.Left, r.Top, w, ht } },
                    };
                }
            }
        }
    }

    static RECT ActiveBounds(IntPtr h)
    {
        CheckTarget(h, false);
        RECT r;
        if (h == IntPtr.Zero || IsIconic(h) || GetForegroundWindow() != h || !GetWindowRect(h, out r))
            throw new ArgumentException("the window is not in front");
        long w = (long)r.Right - r.Left, ht = (long)r.Bottom - r.Top;
        if (w < 24 || ht < 15 || w > 16384 || ht > 16384 || w * ht > 20000000)
            throw new ArgumentException("bad window size");
        return r;
    }

    // Узкая полоса для поиска нарисованных значков. Полный кадр остаётся в процессе.
    public static Dictionary<string, object> Panel(IntPtr h, string edge)
    {
        var r = ActiveBounds(h);
        using (var bmp = Grab(h, r, true))
        {
            var panel = PanelData(bmp, r, edge);
            if (!ActiveBounds(h).Equals(r)) throw new ArgumentException("window moved during capture");
            return panel;
        }
    }

    static Dictionary<string, object> PanelData(Bitmap bmp, RECT r, string edge)
    {
        int w = r.Right - r.Left, ht = r.Bottom - r.Top;
        bool vertical = edge == "left" || edge == "right";
        int along = vertical ? ht : w, across = vertical ? w : ht;
        int width = Math.Min(along, 1440);
        int strip = Math.Min(across / 3, 160 * along / width);
        int height = strip * width / along;
        if (height < 12 || width < 48) throw new ArgumentException("panel too small");
        int offset = edge == "bottom" || edge == "right" ? across - strip : 0;
        var src = vertical ? new Rectangle(offset, 0, strip, ht) : new Rectangle(0, offset, w, strip);
        var dest = new Rectangle(0, 0, vertical ? height : width, vertical ? width : height);
        using (var small = new Bitmap(dest.Width, dest.Height, PixelFormat.Format32bppRgb))
        {
            using (var g = Graphics.FromImage(small))
            {
                g.InterpolationMode = InterpolationMode.HighQualityBilinear;
                g.DrawImage(bmp, dest, src, GraphicsUnit.Pixel);
            }
            var gray = new byte[width * height];
            var data = small.LockBits(dest, ImageLockMode.ReadOnly, PixelFormat.Format32bppRgb);
            try
            {
                // Первая координата всегда идёт вдоль края, сверху вниз или слева направо.
                var line = new byte[dest.Width * 4];
                for (int j = 0; j < dest.Height; j++)
                {
                    Marshal.Copy(IntPtr.Add(data.Scan0, data.Stride * j), line, 0, line.Length);
                    for (int i = 0; i < dest.Width; i++)
                        gray[vertical ? i * width + j : j * width + i] = (byte)((29 * line[4*i] + 150 * line[4*i+1] + 77 * line[4*i+2]) >> 8);
                }
            }
            finally { small.UnlockBits(data); }
            return new Dictionary<string, object> {
                { "edge", edge }, { "gray", Convert.ToBase64String(gray) }, { "width", width }, { "height", height },
                { "rect", new[] { r.Left, r.Top, w, ht } }, { "strip", strip } };
        }
    }

    // Снимок не покидает процесс. Для сравнения достаточно 24 × 15 средних цветов.
    public static Dictionary<string, object> Overview(IntPtr h)
    {
        var r = ActiveBounds(h);
        using (var bmp = Grab(h, r, true))
        using (var small = new Bitmap(24, 15))
        {
            using (var g = Graphics.FromImage(small))
            {
                g.InterpolationMode = InterpolationMode.HighQualityBilinear;
                g.DrawImage(bmp, 0, 0, 24, 15);
            }
            var grid = new int[360];
            for (int i = 0; i < grid.Length; i++) grid[i] = small.GetPixel(i % 24, i / 24).ToArgb() & 0xffffff;
            if (!ActiveBounds(h).Equals(r)) throw new ArgumentException("window moved during capture");
            return new Dictionary<string, object> { { "grid", grid }, { "rect", new[] { r.Left, r.Top, r.Right-r.Left, r.Bottom-r.Top } } };
        }
    }

    static Bitmap Grab(IntPtr h, RECT r, bool opaque = false)
    {
        int w = r.Right - r.Left, ht = r.Bottom - r.Top;
        // PrintWindow может оставить нулевую альфу. При уменьшении сетки учитываем только RGB.
        var bmp = new Bitmap(w, ht, opaque ? PixelFormat.Format32bppRgb : PixelFormat.Format32bppArgb);
        try
        {
            using (var g = Graphics.FromImage(bmp))
            {
                bool ok = false;
                if (h != IntPtr.Zero)
                {
                    // PW_RENDERFULLCONTENT: окно целиком, даже если его частично закрывают другие.
                    var hdc = g.GetHdc();
                    try { ok = PrintWindow(h, hdc, 2); } finally { g.ReleaseHdc(hdc); }
                }
                // Окно, которое не умеет рисовать себя в снимок, — отказ: снимок его места на экране захватил бы окна поверх
                // (например, менеджер паролей). Весь экран снимается только после проверки VisibleProtected.
                if (!ok && h != IntPtr.Zero) throw new ArgumentException("this window cannot be captured on its own");
                if (!ok) g.CopyFromScreen(r.Left, r.Top, 0, 0, new Size(w, ht));
            }
            return bmp;
        }
        catch { bmp.Dispose(); throw; }
    }

    static string VisibleProtected()
    {
        string found = null;
        EnumWindows((h, _) =>
        {
            if (!IsWindowVisible(h) || IsIconic(h)) return true;
            var p = ProcName(h);
            if (NoTouch.Contains(p)) { found = p; return false; }
            return true;
        }, IntPtr.Zero);
        return found;
    }

    // ---------- чтение: дерево доступности ----------
    // От диалога в ядро уходят только роли известных полей. Значения, пути и имена файлов не нужны.
    static string FieldRole(string label)
    {
        switch ((label ?? "").Replace("&", "").Trim().TrimEnd(':').Trim().ToLowerInvariant())
        {
            case "имя файла": case "file name": case "filename": return "filename";
            case "тип файла": case "формат файла": case "save as type": case "file format": return "format";
            case "принтер": case "выберите принтер": case "printer": case "select printer": return "printer";
            case "копии": case "число копий": case "количество копий": case "copies": case "number of copies": return "copies";
            case "найти": case "что": case "find what": case "find": return "find";
            case "чем": case "заменить на": case "replace with": return "replacement";
            default: return "";
        }
    }
    // Идентификаторы и клавиши могут зависеть от программы. Возвращаем только гипотезу из словаря.
    static string IconRole(string id, string key)
    {
        switch ((id ?? "").ToLowerInvariant())
        {
            case "fileprint": case "printbutton": case "btnprint": return "print";
            case "filesaveas": case "saveasbutton": case "btnsaveas": return "saveAs";
            case "editfind": case "findbutton": case "btnfind": return "find";
            case "editreplace": case "replacebutton": return "replace";
            case "zoomin": case "zoominbutton": return "zoom";
            case "insertpicture": case "insertpicturebutton": return "picture";
            case "filterbutton": case "autofilter": return "filter";
            case "mergecells": case "mergecellsbutton": return "merge";
            case "wraptext": case "wraptextbutton": return "wrap";
            case "fontcolor": case "fontcolorbutton": return "color";
        }
        switch ((key ?? "").Replace(" ", "").ToUpperInvariant())
        {
            case "CTRL+P": return "print";
            case "CTRL+F": return "find";
            case "CTRL+H": return "replace";
            case "CTRL++": return "zoom";
            case "CTRL+SHIFT+S": return "saveAs";
            default: return "";
        }
    }
    // Событие лишь разрешает перепроверить шаг. Не передаём текст, вкладку или координаты.
    public static bool WaitStep(IntPtr h, string kind)
    {
        var bounds = ActiveBounds(h);
        int changed = 0;
        var root = AutomationElement.FromHandle(h);
        AutomationElement bar = null;
        AutomationEventHandler selected = (sender, args) =>
        {
            try
            {
                if (((AutomationElement)sender).Current.ControlType == ControlType.TabItem)
                    Interlocked.Exchange(ref changed, 1);
            }
            catch (ElementNotAvailableException) { }
        };
        AutomationPropertyChangedEventHandler message = (sender, args) =>
        {
            if (StatusMessage(args.NewValue as string) != null) Interlocked.Exchange(ref changed, 1);
        };
        try
        {
            if (kind != "status")
                Automation.AddAutomationEventHandler(SelectionItemPattern.ElementSelectedEvent, root, TreeScope.Descendants, selected);
            if (kind != "tabs")
            {
                bar = root.FindFirst(TreeScope.Descendants, new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.StatusBar));
                if (bar != null && !bar.Current.IsOffscreen && !bar.Current.IsPassword)
                    Automation.AddAutomationPropertyChangedEventHandler(bar, TreeScope.Subtree, message, AutomationElement.NameProperty);
                else if (kind == "status") return false;
            }
            for (int i = 0; i < 100; i++)
            {
                if (GetForegroundWindow() != h || !ActiveBounds(h).Equals(bounds)) return false;
                if (Interlocked.CompareExchange(ref changed, 0, 0) != 0) return true;
                Thread.Sleep(250);
            }
            return false;
        }
        finally
        {
            // У этого процесса только одно ожидание. Основные «руки» работают отдельно.
            Automation.RemoveAllEventHandlers();
        }
    }

    // Только целые фразы из строки состояния. Исходная строка не возвращается.
    static string StatusMessage(string text)
    {
        if (String.IsNullOrWhiteSpace(text) || text.Length > 64) return null;
        switch (text.Trim().TrimEnd('.').ToLowerInvariant())
        {
            case "файл сохранён": case "файл сохранен": case "документ сохранён": case "документ сохранен":
            case "file saved": case "document saved": return "saved";
            case "ошибка сохранения": case "не удалось сохранить файл": case "save failed": case "error saving file": return "saveFailed";
            case "сохранение отменено": case "save canceled": case "save cancelled": return "saveCanceled";
            case "pdf сохранён": case "pdf сохранен": case "pdf saved": case "pdf created": case "pdf создан": return "pdfSaved";
            case "экспорт завершён": case "экспорт завершен": case "export complete": case "export completed": return "exported";
            case "ошибка экспорта": case "экспорт не удался": case "export failed": return "exportFailed";
            case "отправлено на печать": case "документ отправлен на печать": case "sent to printer": case "sent to print": return "printSent";
            case "ошибка печати": case "печать не удалась": case "printing failed": case "print failed": return "printFailed";
            case "печать отменена": case "printing canceled": case "printing cancelled": case "print cancelled": case "print canceled": return "printCanceled";
            case "совпадений не найдено": case "ничего не найдено": case "no matches found": case "no results found": return "noMatches";
            case "замена завершена": case "replacement complete": case "replace completed": return "replaced";
            default: return null;
        }
    }

    static bool IsKnownToggle(string name)
    {
        switch (name.Replace("&", "").Trim().ToLowerInvariant())
        {
            case "фильтр": case "фильтры": case "создать фильтр": case "filter": case "create a filter":
            case "линейка": case "ruler": case "сетка": case "grid": case "gridlines":
            case "жирный": case "полужирный": case "bold": case "курсив": case "italic":
            case "подчеркивание": case "подчёркивание": case "underline": case "перенос текста": case "wrap text":
            case "автосохранение": case "autosave": return true;
            default: return false;
        }
    }

    public static Dictionary<string, object> ReadA11y(IntPtr h, int maxItems, bool labelsOnly = false, bool commands = false, bool dialog = false, Rectangle? area = null, bool layout = false, bool outcomes = false)
    {
        CheckTarget(h, false);
        var bounds = labelsOnly ? ActiveBounds(h) : new RECT();
        bool incomplete = false;
        var regions = layout && labelsOnly && commands && !dialog && !area.HasValue ? new List<object>() : null;
        var signals = outcomes && labelsOnly && commands && !dialog && !area.HasValue ? new HashSet<string>() : null;
        var root = AutomationElement.FromHandle(h);
        var walker = TreeWalker.ControlViewWalker;
        var items = new List<Dictionary<string, object>>();
        int chars = 0, visited = 0;
        var stack = new Stack<Tuple<AutomationElement, int, string, int, bool>>();
        stack.Push(Tuple.Create(root, 0, "", 0, false));
        var deadline = DateTime.UtcNow.AddSeconds(6);
        while (stack.Count > 0 && items.Count < maxItems && chars < 30000 && visited < 3000 && DateTime.UtcNow < deadline)
        {
            var cur = stack.Pop(); var el = cur.Item1; visited++;
            try
            {
                var c = el.Current;
                string type = c.ControlType.ProgrammaticName.Replace("ControlType.", ""), value = "";
                bool status = signals != null && (type == "StatusBar" || cur.Item5 && (type == "Group" || type == "Pane" || type == "Text"))
                    && !c.IsPassword && !c.IsOffscreen;
                if (status && (type == "StatusBar" || type == "Text"))
                {
                    var box = c.BoundingRectangle;
                    if (!box.IsEmpty && box.Width > 0 && box.Height > 0 && box.Left >= bounds.Left && box.Top >= bounds.Top &&
                        box.Right <= bounds.Right && box.Bottom <= bounds.Bottom)
                    {
                        var code = StatusMessage(c.Name);
                        if (code != null) signals.Add(code);
                    }
                }
                // Для подсказок достаточно команд. Не выбираем текст документов и значения полей.
                bool command = type == "Button" || type == "SplitButton" || type == "TabItem" || type == "MenuItem" ||
                    type == "CheckBox" || type == "ToggleButton" || type == "ComboBox" || type == "TreeItem" || type == "ListItem";
                string name = area.HasValue || (regions != null && (!command && type != "Group" && type != "ToolBar" || c.IsPassword)) ? "" : (c.Name ?? "");
                // Только роль и границы. Не запрашиваем текст документа и значения полей.
                if (regions != null && (type == "ToolBar" || type == "MenuBar" || type == "StatusBar" ||
                    type == "Document" || type == "DataGrid" || type == "Tree") && !c.IsPassword && !c.IsOffscreen)
                {
                    var box = c.BoundingRectangle;
                    // 65-я область делает схему непригодной для сравнения, но поиск команд независим.
                    if (regions.Count <= 64 && !box.IsEmpty && !double.IsInfinity(box.X) && box.Width > 0 && box.Height > 0)
                        regions.Add(new { type = type, rect = new[] { (int)box.X, (int)box.Y, (int)box.Width, (int)box.Height } });
                }
                string group = cur.Item3;
                bool fromTip = false;
                int toolbar = cur.Item4;
                string icon = "";
                bool button = type == "Button" || type == "SplitButton" || type == "CheckBox" || type == "ToggleButton";
                if (area.HasValue)
                {
                    var part = AreaItem(el, type, area.Value);
                    if (part != null) { items.Add(part); chars += ((string)part["name"]).Length; }
                }
                else if (dialog && !c.IsPassword)
                {
                    command = type == "Edit" || type == "ComboBox" || type == "Spinner";
                    name = command ? FieldRole(name) : "";
                    if (command && name.Length == 0)
                    {
                        var label = c.LabeledBy;
                        if (label != null && !label.Current.IsPassword) name = FieldRole(label.Current.Name);
                    }
                }
                else if (commands && !c.IsPassword)
                {
                    if (type == "ToolBar") toolbar = visited;
                    if ((type == "Group" || type == "ToolBar") && name.Length > 0 && name.Length <= 64) group = name;
                    if (button && String.IsNullOrWhiteSpace(name))
                    {
                        name = "";
                        string tip = c.HelpText ?? "";
                        if (!String.IsNullOrWhiteSpace(tip) && tip.Length <= 90 && tip.IndexOfAny(new[] { '\r', '\n' }) < 0) { name = tip; fromTip = true; }
                        else icon = IconRole(c.AutomationId, c.AcceleratorKey);
                    }
                }
                // Поля паролей не читаем никогда.
                if (!labelsOnly && !area.HasValue && !c.IsPassword)
                {
                    object vp;
                    if (el.TryGetCurrentPattern(ValuePattern.Pattern, out vp)) value = ((ValuePattern)vp).Current.Value ?? "";
                    // Документы (Блокнот, Word) отдают текст через TextPattern, а не ValuePattern.
                    object tp;
                    if (value.Length == 0 && el.TryGetCurrentPattern(TextPattern.Pattern, out tp)) value = ((TextPattern)tp).DocumentRange.GetText(4000) ?? "";
                }
                if (value.Length > 2000) value = value.Substring(0, 2000) + "…";
                if (name.Length > 500) name = name.Substring(0, 500) + "…";
                bool toolbarButton = commands && !dialog && toolbar > 0 && button && !c.IsPassword;
                if (!area.HasValue && (c.IsPassword || toolbarButton || icon.Length > 0 || ((!commands || command) && (name.Length > 0 || value.Length > 0))) && !c.IsOffscreen)
                {
                    var b = c.BoundingRectangle;
                    if (commands && c.IsPassword) name = "";
                    var it = new Dictionary<string, object> { { "id", items.Count }, { "type", type }, { "name", name } };
                    if (commands && group.Length > 0 && !c.IsPassword) it["group"] = group;
                    if (fromTip) it["fromTip"] = true;
                    if (toolbarButton) it["toolbar"] = toolbar;
                    if (icon.Length > 0) it["icon"] = icon;
                    if (value.Length > 0) it["value"] = value;
                    if (c.IsPassword) it["password_field"] = true;
                    if (!c.IsEnabled) it["disabled"] = true;
                    if (labelsOnly && commands && !dialog && !c.IsPassword && !fromTip && (button || type == "MenuItem")
                        && IsKnownToggle(name))
                    {
                        // Только явное состояние переключателя, без содержимого поля.
                        object toggle;
                        if (el.TryGetCurrentPattern(TogglePattern.Pattern, out toggle))
                        {
                            var state = ((TogglePattern)toggle).Current.ToggleState;
                            if (state == ToggleState.On || state == ToggleState.Off) it["checked"] = state == ToggleState.On;
                        }
                    }
                    if (labelsOnly && (type == "TabItem" || type == "MenuItem" || type == "Button" || type == "SplitButton"))
                    {
                        object pattern;
                        if (el.TryGetCurrentPattern(ExpandCollapsePattern.Pattern, out pattern))
                        {
                            var state = ((ExpandCollapsePattern)pattern).Current.ExpandCollapseState;
                            if (state != ExpandCollapseState.LeafNode) it["submenu"] = true;
                            if (state == ExpandCollapseState.Expanded) it["expanded"] = true;
                        }
                        if (el.TryGetCurrentPattern(SelectionItemPattern.Pattern, out pattern) && ((SelectionItemPattern)pattern).Current.IsSelected)
                            it["selected"] = true;
                    }
                    if (!b.IsEmpty && !double.IsInfinity(b.X)) it["rect"] = new[] { (int)b.X, (int)b.Y, (int)b.Width, (int)b.Height };
                    items.Add(it); chars += name.Length + value.Length;
                }
                if (cur.Item2 < 30)
                {
                    var kids = new List<AutomationElement>();
                    var k = walker.GetFirstChild(el);
                    for (; k != null && kids.Count < 300; k = walker.GetNextSibling(k)) kids.Add(k);
                    if (labelsOnly && k != null) incomplete = true;
                    for (int i = kids.Count - 1; i >= 0; i--) stack.Push(Tuple.Create(kids[i], cur.Item2 + 1, group, toolbar, status));
                }
                else if (labelsOnly && walker.GetFirstChild(el) != null) incomplete = true;
            }
            catch (ElementNotAvailableException) { if (labelsOnly) incomplete = true; }
        }
        if (labelsOnly && !ActiveBounds(h).Equals(bounds)) throw new ArgumentException("window changed during inspection");
        var result = new Dictionary<string, object> { { "mode", "a11y" }, { "items", items }, { "truncated", incomplete || stack.Count > 0 } };
        if (regions != null) result["regions"] = regions;
        if (signals != null) result["signals"] = signals.ToArray();
        return result;
    }

    /** Что находится в точке экрана: окно верхнего уровня и элемент (для текста карточки «нажать на …»). */
    public static Dictionary<string, object> At(int x, int y)
    {
        var top = GetAncestor(WindowFromPoint(new POINT { X = x, Y = y }), 2);
        string name = "", type = "";
        try
        {
            var el = AutomationElement.FromPoint(new System.Windows.Point(x, y));
            if (el != null) { name = el.Current.Name ?? ""; type = el.Current.ControlType.ProgrammaticName.Replace("ControlType.", ""); }
        }
        catch { }
        if (name.Length > 120) name = name.Substring(0, 120) + "…";
        return new Dictionary<string, object> { { "hwnd", top.ToInt64().ToString() }, { "name", name }, { "type", type } };
    }

    // ---------- чтение: OCR Windows ----------
    public static Dictionary<string, object> ReadOcr(IntPtr h, bool foreground = false)
    {
        CheckTarget(h, false);
        if (IsIconic(h)) throw new ArgumentException("the window is minimized: restore it first");
        RECT r; GetWindowRect(h, out r);
        if (foreground) r = ActiveBounds(h);
        using (var bmp = Grab(h, r))
        {
            var lines = Ocr.Recognize(bmp, r.Left, r.Top);
            if (foreground && !ActiveBounds(h).Equals(r)) throw new ArgumentException("window moved during OCR");
            return new Dictionary<string, object> { { "mode", "ocr" }, { "lines", lines } };
        }
    }

    // ---------- ввод ----------
    static void Foreground(IntPtr h)
    {
        if (IsIconic(h)) ShowWindow(h, 9);
        if (GetForegroundWindow() == h) return;
        keybd_event(0x12, 0, 0, UIntPtr.Zero); keybd_event(0xE8, 0, 0, UIntPtr.Zero); keybd_event(0xE8, 0, 2, UIntPtr.Zero); keybd_event(0x12, 0, 2, UIntPtr.Zero);
        SetForegroundWindow(h);
        for (int i = 0; i < 20 && GetForegroundWindow() != h; i++) Thread.Sleep(25);
        if (GetForegroundWindow() != h) throw new ArgumentException("could not bring the window to the front; ask the human to click it");
    }

    /** Способ B (ТЗ 4.2, этап 6б, D-056): печать фразы человека в окно агента, которое человек сам выбрал в панели.
     *  Терминал разрешён (агент живёт в нём), но только обычные знаки: ни Enter, ни Tab, ни управляющих символов.
     *  Enter — отдельной операцией и только по слову человека «отправь». Защищённые программы — как всегда, нельзя. */
    // «Руки» сами помнят, куда и когда напечатали: Enter — только в то же окно и не позже чем через 2 минуты (D-057).
    static IntPtr lastDeliverWindow = IntPtr.Zero;
    static DateTime lastDeliverAt = DateTime.MinValue;
    // У вкладок Windows Terminal одно окно; заголовок окна — это заголовок активной вкладки.
    // Сменилась вкладка (например, с агента на PowerShell) — Enter не нажимаем.
    static string lastDeliverTitle = "";
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
    static string TitleOf(IntPtr h) { var sb = new StringBuilder(512); GetWindowText(h, sb, sb.Capacity); return sb.ToString(); }

    static void CheckDeliverTarget(IntPtr h, string process)
    {
        CheckTarget(h, false);
        // Тот же процесс, что человек выбрал в панели: номер окна мог достаться другой программе.
        if (string.IsNullOrEmpty(process) || !string.Equals(ProcName(h), process, StringComparison.OrdinalIgnoreCase))
            throw new ArgumentException("the agent window now belongs to another program: choose it again");
    }
    static bool BadChar(char ch)
    {
        var c = char.GetUnicodeCategory(ch);
        return ch < 0x20 || ch == 0x7f || c == System.Globalization.UnicodeCategory.Control || c == System.Globalization.UnicodeCategory.Format
            || c == System.Globalization.UnicodeCategory.LineSeparator || c == System.Globalization.UnicodeCategory.ParagraphSeparator
            || c == System.Globalization.UnicodeCategory.PrivateUse || c == System.Globalization.UnicodeCategory.OtherNotAssigned;
    }

    public static Dictionary<string, object> DeliverEnter(IntPtr h, string process)
    {
        CheckDeliverTarget(h, process);
        if (lastDeliverWindow != h || (DateTime.UtcNow - lastDeliverAt).TotalSeconds > 120)
            throw new ArgumentException("nothing was typed into this window recently");
        if (TitleOf(h) != lastDeliverTitle) { lastDeliverWindow = IntPtr.Zero; throw new ArgumentException("the window or tab changed since Ywon typed: nothing is sent"); }
        lastDeliverWindow = IntPtr.Zero;
        Foreground(h);
        // Прямо перед Enter: окно всё ещё впереди (человек мог переключиться).
        if (GetForegroundWindow() != h) return new Dictionary<string, object> { { "typed", 0 }, { "stopped", "the window is not in front" } };
        KeyTap(0x0D, false);
        return new Dictionary<string, object> { { "enter", true } };
    }

    /** Фокус стоит в поле пароля (UIA IsPassword) окна h. Нет фокуса, чужой процесс, ошибка UIA — нет. */
    static bool FocusIsPassword(IntPtr h)
    {
        try
        {
            uint pid; GetWindowThreadProcessId(h, out pid);
            var el = AutomationElement.FocusedElement;
            return el != null && el.Current.ProcessId == (int)pid && el.Current.IsPassword;
        }
        catch { return false; }
    }

    /** Окно — терминал или консоль (по имени процесса или классу): человеку туда вводить можно, поле пароля не проверяем. */
    static bool IsTerminalWindow(IntPtr h)
    {
        var cls = new StringBuilder(64); GetClassName(h, cls, cls.Capacity);
        return NoInput.Contains(ProcName(h)) || ConsoleClasses.Contains(cls.ToString());
    }

    /** secret = true (ввод пароля агентом): терминалы и консоли нельзя, печатаем только если курсор в поле пароля.
     *  human = true (человек из листа/панели): любое окно, кроме защищённых и Ywon (Hwnd их уже отсёк); поле пароля нужно везде, кроме терминалов и консолей.
     *  Перед КАЖДЫМ знаком заново: то же окно впереди, тот же процесс и (если нужно) фокус в поле пароля. Любая смена — стоп. */
    public static Dictionary<string, object> Deliver(IntPtr h, string text, string process, bool secret, bool human)
    {
        CheckDeliverTarget(h, process);
        if (secret) CheckTarget(h, true);
        if (text.Length == 0 || text.Length > 2000) throw new ArgumentException("text must be 1-2000 characters");
        foreach (var ch in text) if (BadChar(ch)) throw new ArgumentException("control or invisible characters are not allowed");
        bool needPassword = secret || (human && !IsTerminalWindow(h));
        lastDeliverWindow = IntPtr.Zero;
        Foreground(h);
        if (GetForegroundWindow() != h) return new Dictionary<string, object> { { "typed", 0 }, { "stopped", "the window did not come to the front" } };
        int n = 0, gen = RemoteInput.Generation;
        foreach (var ch in text)
        {
            if (GetForegroundWindow() != h || !string.Equals(ProcName(h), process, StringComparison.OrdinalIgnoreCase)) return new Dictionary<string, object> { { "typed", n }, { "stopped", "the window lost focus" } };
            if (needPassword && !FocusIsPassword(h)) return new Dictionary<string, object> { { "typed", n }, { "stopped", "the focused field is not a password field" } };
            if (RemoteInput.Generation != gen) return new Dictionary<string, object> { { "typed", n }, { "stopped", "aborted" } };
            var down = KeyInput(0, ch, KEYEVENTF_UNICODE); var up = KeyInput(0, ch, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP);
            SendInput(2, new[] { down, up }, Marshal.SizeOf(typeof(INPUT)));
            n++;
            Thread.Sleep(3);
        }
        lastDeliverWindow = h; lastDeliverAt = DateTime.UtcNow; lastDeliverTitle = TitleOf(h);
        return new Dictionary<string, object> { { "typed", n } };
    }

    public static Dictionary<string, object> Type(IntPtr h, string text)
    {
        CheckTarget(h, true);
        if (text.Length > 2000) throw new ArgumentException("text too long");
        Foreground(h);
        int n = 0;
        foreach (var ch in text)
        {
            // Окно ушло с переднего плана (человек переключился) — прекращаем, чтобы не печатать в чужое окно.
            // Перед каждым символом: окно ушло с переднего плана (человек переключился, всплыло другое окно) — прекращаем.
            if (GetForegroundWindow() != h) return new Dictionary<string, object> { { "typed", n }, { "stopped", "the window lost focus" } };
            if (ch == '\r') { n++; continue; }
            if (ch == '\n') KeyTap(0x0D, false);
            else if (ch == '\t') KeyTap(0x09, false);
            else
            {
                var down = KeyInput(0, ch, KEYEVENTF_UNICODE); var up = KeyInput(0, ch, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP);
                SendInput(2, new[] { down, up }, Marshal.SizeOf(typeof(INPUT)));
            }
            n++;
            Thread.Sleep(3);
        }
        return new Dictionary<string, object> { { "typed", n } };
    }

    static readonly Dictionary<string, ushort> Vk = BuildVk();
    static Dictionary<string, ushort> BuildVk()
    {
        var d = new Dictionary<string, ushort>(StringComparer.OrdinalIgnoreCase) {
            { "ctrl", 0x11 }, { "shift", 0x10 }, { "alt", 0x12 }, { "win", 0x5B }, { "enter", 0x0D }, { "tab", 0x09 }, { "esc", 0x1B }, { "escape", 0x1B },
            { "space", 0x20 }, { "backspace", 0x08 }, { "delete", 0x2E }, { "insert", 0x2D }, { "home", 0x24 }, { "end", 0x23 },
            { "pageup", 0x21 }, { "pagedown", 0x22 }, { "up", 0x26 }, { "down", 0x28 }, { "left", 0x25 }, { "right", 0x27 },
        };
        for (char c = 'A'; c <= 'Z'; c++) d[c.ToString()] = c;
        for (char c = '0'; c <= '9'; c++) d[c.ToString()] = c;
        for (int i = 1; i <= 24; i++) d["F" + i] = (ushort)(0x6F + i);
        return d;
    }
    static readonly HashSet<ushort> Extended = new HashSet<ushort> { 0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x26, 0x28, 0x25, 0x27, 0x5B };

    public static Dictionary<string, object> Hotkey(IntPtr h, string keys)
    {
        CheckTarget(h, true);
        var parts = keys.Split('+').Select(p => p.Trim()).ToList();
        if (parts.Count < 1 || parts.Count > 4) throw new ArgumentException("bad keys");
        var codes = new List<ushort>();
        foreach (var p in parts) { ushort v; if (!Vk.TryGetValue(p, out v)) throw new ArgumentException("unknown key: " + p); codes.Add(v); }
        Foreground(h);
        // Классическое поле Windows не знает Ctrl+A: текст остался бы невыделенным, и новое приписалось бы к старому.
        IntPtr field;
        if (codes.Count == 2 && codes[0] == 0x11 && codes[1] == 'A' && (field = ClassicEdit(h)) != IntPtr.Zero)
        {
            IntPtr done;
            if (SendMessageTimeout(field, 0x00B1 /* EM_SETSEL */, IntPtr.Zero, new IntPtr(-1), 2, 500, out done) != IntPtr.Zero)
                return new Dictionary<string, object> { { "sent", keys } };
        }
        foreach (var c in codes.Take(codes.Count - 1)) KeyDown(c);
        KeyTap(codes.Last(), false);
        foreach (var c in codes.Take(codes.Count - 1).Reverse()) KeyUp(c);
        // Программа должна разобрать сочетание до следующего ввода: иначе первая буква текста терялась (считалась нажатой с Ctrl).
        Thread.Sleep(40);
        IntPtr idle; SendMessageTimeout(h, 0, IntPtr.Zero, IntPtr.Zero, 2, 300, out idle);
        return new Dictionary<string, object> { { "sent", keys } };
    }

    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern IntPtr SendMessageTimeout(IntPtr h, uint msg, IntPtr w, IntPtr l, uint flags, uint ms, out IntPtr result);
    [StructLayout(LayoutKind.Sequential)] struct GuiInfo { public int cbSize, flags; public IntPtr hwndActive, hwndFocus, hwndCapture, hwndMenuOwner, hwndMoveSize, hwndCaret; public RECT rcCaret; }
    [DllImport("user32.dll")] static extern bool GetGUIThreadInfo(uint thread, ref GuiInfo info);
    [DllImport("user32.dll", EntryPoint = "GetWindowThreadProcessId")] static extern uint ThreadOf(IntPtr h, IntPtr pid);
    [DllImport("user32.dll", CharSet = CharSet.Unicode, EntryPoint = "GetClassName")] static extern int ClassOf(IntPtr h, StringBuilder s, int n);
    /** Поле с курсором ввода в этом окне, если оно классическое (Edit, WinForms). */
    static IntPtr ClassicEdit(IntPtr h)
    {
        var g = new GuiInfo { cbSize = Marshal.SizeOf(typeof(GuiInfo)) };
        if (!GetGUIThreadInfo(ThreadOf(h, IntPtr.Zero), ref g) || g.hwndFocus == IntPtr.Zero || GetAncestor(g.hwndFocus, 2) != h) return IntPtr.Zero;
        var s = new StringBuilder(128); ClassOf(g.hwndFocus, s, s.Capacity);
        var c = s.ToString();
        return c.Equals("Edit", StringComparison.OrdinalIgnoreCase) || c.StartsWith("WindowsForms10.EDIT", StringComparison.OrdinalIgnoreCase) ? g.hwndFocus : IntPtr.Zero;
    }

    /** Клик в точке окна (x, y — пиксели от левого верхнего угла окна). Точка должна быть видна, а не закрыта другим окном. */
    public static Dictionary<string, object> Click(IntPtr h, int x, int y, string button, bool dbl, string expectName, string expectType)
    {
        CheckTarget(h, true);
        if (IsIconic(h)) throw new ArgumentException("the window is minimized: restore it first");
        RECT r; GetWindowRect(h, out r);
        int px = r.Left + x, py = r.Top + y;
        if (px < r.Left || py < r.Top || px >= r.Right || py >= r.Bottom) throw new ArgumentException("the point is outside the window");
        Foreground(h);
        if (GetAncestor(WindowFromPoint(new POINT { X = px, Y = py }), 2) != h) throw new ArgumentException("the point is covered by another window");
        var at = At(px, py);
        // Под точкой должно быть ровно то, что было названо на карточке: страница могла прокрутиться или смениться.
        if (expectName != null && ((string)at["name"] != expectName || (expectType != null && (string)at["type"] != expectType)))
            throw new ArgumentException("the element under the point changed after confirmation");
        SetCursorPos(px, py);
        uint dn = button == "right" ? 0x0008u : 0x0002u, upf = button == "right" ? 0x0010u : 0x0004u;
        for (int i = 0; i < (dbl ? 2 : 1); i++)
        {
            SendInput(2, new[] { MouseInput(dn, 0), MouseInput(upf, 0) }, Marshal.SizeOf(typeof(INPUT)));
            Thread.Sleep(40);
        }
        return new Dictionary<string, object> { { "clicked", new[] { px, py } }, { "element", at["name"] }, { "type", at["type"] } };
    }

    public static Dictionary<string, object> Scroll(IntPtr h, string direction, int amount)
    {
        CheckTarget(h, false);
        if (IsIconic(h)) throw new ArgumentException("the window is minimized: restore it first");
        RECT r; GetWindowRect(h, out r);
        int px = (r.Left + r.Right) / 2, py = (r.Top + r.Bottom) / 2;
        Foreground(h);
        if (GetAncestor(WindowFromPoint(new POINT { X = px, Y = py }), 2) != h) throw new ArgumentException("the window is covered by another window");
        SetCursorPos(px, py);
        int clicks = Math.Max(1, Math.Min(20, amount));
        bool horiz = direction == "left" || direction == "right";
        int sign = direction == "down" || direction == "left" ? -1 : 1;
        for (int i = 0; i < clicks; i++) { SendInput(1, new[] { MouseInput(horiz ? 0x1000u : 0x0800u, (uint)(sign * 120)) }, Marshal.SizeOf(typeof(INPUT))); Thread.Sleep(15); }
        return new Dictionary<string, object> { { "scrolled", direction }, { "clicks", clicks } };
    }

    // ---------- обучение: дождаться клика человека ----------
    /** Ждёт, пока человек нажмёт и отпустит левую кнопку внутри прямоугольника (физические пиксели экрана).
     *  Только наблюдает за кнопкой и курсором — ничего не перехватывает и не нажимает. */
    public static Dictionary<string, object> WaitClick(IntPtr h, System.Collections.ArrayList bounds, System.Collections.ArrayList rect, int timeoutMs)
    {
        CheckTarget(h, false);
        if (bounds == null || bounds.Count != 4) throw new ArgumentException("window bounds missing");
        int left = Convert.ToInt32(bounds[0]), top = Convert.ToInt32(bounds[1]);
        int width = Convert.ToInt32(bounds[2]), height = Convert.ToInt32(bounds[3]);
        if (rect == null || rect.Count != 4) throw new ArgumentException("rect: [x, y, w, h]");
        int x = Convert.ToInt32(rect[0]), y = Convert.ToInt32(rect[1]), w = Convert.ToInt32(rect[2]), targetHeight = Convert.ToInt32(rect[3]);
        // Небольшой запас по краям: человек попадает «примерно туда».
        int pad = 6;
        var until = DateTime.UtcNow.AddMilliseconds(Math.Max(1000, Math.Min(300000, timeoutMs)));
        bool wasDown = (GetAsyncKeyState(0x01) & 0x8000) != 0, downInside = false;
        while (DateTime.UtcNow < until)
        {
            bool down = (GetAsyncKeyState(0x01) & 0x8000) != 0;
            POINT p; GetCursorPos(out p);
            RECT current;
            if (!GetWindowRect(h, out current) || IsIconic(h) || current.Left != left || current.Top != top ||
                current.Right - current.Left != width || current.Bottom - current.Top != height)
                return new Dictionary<string, object> { { "clicked", false }, { "reason", "window changed; read it again before pointing" } };
            bool inside = p.X >= x - pad && p.Y >= y - pad && p.X < x + w + pad && p.Y < y + targetHeight + pad;
            if (down && !wasDown) downInside = inside && GetAncestor(WindowFromPoint(p), 2) == h;
            if (!down && wasDown && downInside && inside) return new Dictionary<string, object> { { "clicked", true }, { "at", new[] { p.X, p.Y } } };
            wasDown = down;
            Thread.Sleep(20);
        }
        return new Dictionary<string, object> { { "clicked", false } };
    }

    // ---------- буфер обмена ----------
    /** Форматы, которыми менеджеры паролей помечают скопированный пароль: такой буфер не читаем. */
    static readonly string[] SecretFormats = { "ExcludeClipboardContentFromMonitorProcessing", "Clipboard Viewer Ignore", "CanIncludeInClipboardHistory" };
    public static Dictionary<string, object> ClipRead()
    {
        for (int i = 0; ; i++)
        {
            try
            {
                var obj = System.Windows.Forms.Clipboard.GetDataObject();
                if (obj != null && SecretFormats.Any(f => obj.GetDataPresent(f)))
                    throw new ArgumentException("the clipboard holds data marked as secret (for example a copied password)");
                var t = System.Windows.Forms.Clipboard.ContainsText() ? System.Windows.Forms.Clipboard.GetText() : "";
                bool cut = t.Length > 20000;
                return new Dictionary<string, object> { { "text", cut ? t.Substring(0, 20000) : t }, { "truncated", cut } };
            }
            catch (ExternalException) { if (i >= 4) throw; Thread.Sleep(60); }
        }
    }
    public static Dictionary<string, object> ClipWrite(string text)
    {
        if (text.Length > 20000) throw new ArgumentException("text too long");
        for (int i = 0; ; i++)
        {
            try { System.Windows.Forms.Clipboard.SetText(text); return new Dictionary<string, object> { { "written", text.Length } }; }
            catch (ExternalException) { if (i >= 4) throw; Thread.Sleep(60); }
        }
    }

    // ---------- WinAPI ----------
    const uint KEYEVENTF_KEYUP = 0x2, KEYEVENTF_UNICODE = 0x4, KEYEVENTF_EXTENDEDKEY = 0x1;
    [StructLayout(LayoutKind.Sequential)] struct INPUT { public uint type; public InputUnion U; }
    [StructLayout(LayoutKind.Explicit)] struct InputUnion { [FieldOffset(0)] public MOUSEINPUT mi; [FieldOffset(0)] public KEYBDINPUT ki; }
    [StructLayout(LayoutKind.Sequential)] struct MOUSEINPUT { public int dx, dy; public uint mouseData, dwFlags, time; public IntPtr dwExtraInfo; }
    [StructLayout(LayoutKind.Sequential)] struct KEYBDINPUT { public ushort wVk, wScan; public uint dwFlags, time; public IntPtr dwExtraInfo; }
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
    [StructLayout(LayoutKind.Sequential)] struct POINT { public int X, Y; }
    static INPUT KeyInput(ushort vk, char scan, uint flags) { return new INPUT { type = 1, U = new InputUnion { ki = new KEYBDINPUT { wVk = vk, wScan = scan, dwFlags = flags } } }; }
    static INPUT MouseInput(uint flags, uint data) { return new INPUT { type = 0, U = new InputUnion { mi = new MOUSEINPUT { dwFlags = flags, mouseData = data } } }; }
    static void KeyDown(ushort vk) { SendInput(1, new[] { KeyInput(vk, '\0', Extended.Contains(vk) ? KEYEVENTF_EXTENDEDKEY : 0) }, Marshal.SizeOf(typeof(INPUT))); }
    static void KeyUp(ushort vk) { SendInput(1, new[] { KeyInput(vk, '\0', KEYEVENTF_KEYUP | (Extended.Contains(vk) ? KEYEVENTF_EXTENDEDKEY : 0)) }, Marshal.SizeOf(typeof(INPUT))); }
    static void KeyTap(ushort vk, bool _) { KeyDown(vk); Thread.Sleep(5); KeyUp(vk); }
    delegate bool EnumProc(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc f, IntPtr l);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr h);
    [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr h, int cmd);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr h, out RECT r);
    [DllImport("user32.dll")] static extern bool PrintWindow(IntPtr h, IntPtr hdc, uint flags);
    [DllImport("user32.dll")] static extern int GetSystemMetrics(int i);
    [DllImport("user32.dll")] static extern IntPtr WindowFromPoint(POINT p);
    [DllImport("user32.dll")] static extern IntPtr GetAncestor(IntPtr h, uint flags);
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern bool SetCursorPos(int x, int y);
    [DllImport("user32.dll")] static extern bool GetCursorPos(out POINT p);
    [DllImport("user32.dll")] static extern short GetAsyncKeyState(int vk);
    [DllImport("user32.dll")] static extern uint SendInput(uint n, INPUT[] inputs, int size);
    [DllImport("user32.dll")] static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
}

/** OCR Windows (Windows.Media.Ocr): встроен в Windows 10/11, работает без интернета. Языки — из профиля пользователя. */
static class Ocr
{
    /** Дождаться асинхронной операции WinRT (не больше 10 с). */
    static T Wait<T>(Windows.Foundation.IAsyncOperation<T> op)
    {
        var until = DateTime.UtcNow.AddSeconds(10);
        while (op.Status == Windows.Foundation.AsyncStatus.Started)
        {
            if (DateTime.UtcNow > until) { op.Cancel(); throw new TimeoutException("OCR timed out"); }
            Thread.Sleep(10);
        }
        if (op.Status != Windows.Foundation.AsyncStatus.Completed) throw new InvalidOperationException("OCR failed: " + op.Status);
        return op.GetResults();
    }

    public static List<Dictionary<string, object>> Recognize(Bitmap bmp, int offX, int offY)
    {
        var engine = Windows.Media.Ocr.OcrEngine.TryCreateFromUserProfileLanguages();
        if (engine == null) throw new ArgumentException("Windows OCR is not available for the user's languages");
        double k = 1;
        int max = (int)Windows.Media.Ocr.OcrEngine.MaxImageDimension;
        Bitmap src = bmp;
        if (bmp.Width > max || bmp.Height > max)
        {
            k = Math.Min(max / (double)bmp.Width, max / (double)bmp.Height);
            src = new Bitmap(bmp, new Size((int)(bmp.Width * k), (int)(bmp.Height * k)));
        }
        try
        {
            // Пиксели → SoftwareBitmap напрямую (без потоков WinRT: им нужен Windows SDK, которого на машине нет).
            var rect = new Rectangle(0, 0, src.Width, src.Height);
            var data = src.LockBits(rect, ImageLockMode.ReadOnly, PixelFormat.Format32bppPArgb);
            var bytes = new byte[src.Width * src.Height * 4];
            try { for (int y = 0; y < src.Height; y++) Marshal.Copy(data.Scan0 + y * data.Stride, bytes, y * src.Width * 4, src.Width * 4); }
            finally { src.UnlockBits(data); }
            var writer = new Windows.Storage.Streams.DataWriter();
            writer.WriteBytes(bytes);
            var sb = Windows.Graphics.Imaging.SoftwareBitmap.CreateCopyFromBuffer(writer.DetachBuffer(),
                Windows.Graphics.Imaging.BitmapPixelFormat.Bgra8, src.Width, src.Height, Windows.Graphics.Imaging.BitmapAlphaMode.Premultiplied);
            var res = Wait(engine.RecognizeAsync(sb));
            var outp = new List<Dictionary<string, object>>();
            foreach (var line in res.Lines.Take(500))
            {
                double x0 = double.MaxValue, y0 = double.MaxValue, x1 = 0, y1 = 0;
                foreach (var w in line.Words) { var b = w.BoundingRect; x0 = Math.Min(x0, b.X); y0 = Math.Min(y0, b.Y); x1 = Math.Max(x1, b.X + b.Width); y1 = Math.Max(y1, b.Y + b.Height); }
                var t = line.Text.Length > 500 ? line.Text.Substring(0, 500) + "…" : line.Text;
                outp.Add(new Dictionary<string, object> { { "text", t },
                    { "rect", new[] { offX + (int)(x0 / k), offY + (int)(y0 / k), (int)((x1 - x0) / k), (int)((y1 - y0) / k) } } });
            }
            return outp;
        }
        finally { if (!ReferenceEquals(src, bmp)) src.Dispose(); }
    }
}
