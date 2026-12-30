// ywon-hands: «руки» Ywon на Windows (D-039). Строки JSON на stdin → строки JSON на stdout.
// Исполняет только то, что прислал core ПОСЛЕ разрешения смотрителя; сам ничего не решает.
// Собирается встроенным csc.exe (.NET Framework 4.8) в apps/desktop/build.mjs.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using Microsoft.Win32;

static class Hands
{
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = 1 << 20 };

    [STAThread]
    static int Main()
    {
        try { SetProcessDpiAwarenessContext(new IntPtr(-4)); } catch { /* старый Windows: работаем без */ }
        Console.InputEncoding = new UTF8Encoding(false);
        var stdout = new StreamWriter(Console.OpenStandardOutput(), new UTF8Encoding(false)) { AutoFlush = true };
        stdout.WriteLine(Json.Serialize(new Dictionary<string, object> { { "ready", true }, { "pid", Process.GetCurrentProcess().Id } }));
        // Строки читает отдельный поток: «отпустить всё» (input.release: остановка показа, выключение управления) выполняется сразу и обрывает идущий набор текста,
        // а не встаёт в очередь за ним. Остальные операции — по одной, в главном потоке (STA), как раньше.
        var queue = new System.Collections.Concurrent.BlockingCollection<string>();
        var reader = new Thread(() =>
        {
            var quick = new JavaScriptSerializer { MaxJsonLength = 1 << 12 };
            try
            {
                string l;
                while ((l = Console.In.ReadLine()) != null)
                {
                    if (l.Length == 0) continue;
                    if (l.Length < 256 && IsRelease(quick, l)) { Handle(l, stdout, Json2); continue; }
                    queue.Add(l);
                }
            }
            finally { queue.CompleteAdding(); }
        }) { IsBackground = true };
        reader.Start();
        foreach (var line in queue.GetConsumingEnumerable()) Handle(line, stdout, Json);
        return 0;
    }
    static readonly JavaScriptSerializer Json2 = new JavaScriptSerializer { MaxJsonLength = 1 << 20 };
    static readonly object OutLock = new object();
    static bool IsRelease(JavaScriptSerializer js, string line)
    {
        try { var d = js.Deserialize<Dictionary<string, object>>(line); object op; return d != null && d.TryGetValue("op", out op) && (op as string) == "input.release"; }
        catch { return false; }
    }
    static void Handle(string line, StreamWriter stdout, JavaScriptSerializer js)
    {
        object id = null;
        Dictionary<string, object> reply;
        try
        {
            if (line.Length > 65536) throw new ArgumentException("request too large");
            var req = js.Deserialize<Dictionary<string, object>>(line);
            id = req.ContainsKey("id") ? req["id"] : null;
            var op = Str(req, "op");
            var args = req.ContainsKey("args") && req["args"] is Dictionary<string, object> ? (Dictionary<string, object>)req["args"] : new Dictionary<string, object>();
            reply = new Dictionary<string, object> { { "id", id }, { "ok", true }, { "result", Run(op, args) } };
        }
        catch (Exception e)
        {
            reply = new Dictionary<string, object> { { "id", id }, { "ok", false }, { "error", e.Message } };
        }
        lock (OutLock) stdout.WriteLine(js.Serialize(reply));
    }

    static object Run(string op, Dictionary<string, object> a)
    {
        switch (op)
        {
            case "ping": return "pong";
            case "windows.list":
                var windows = ListWindows(PidSet(a));
                // Внутренний запрос для объяснения сообщения. Только прямой диалог
                // видимого окна из отфильтрованного списка, в том же процессе.
                if (a.ContainsKey("inspect") && true.Equals(a["inspect"]))
                {
                    string parent = GetWindow(GetForegroundWindow(), GW_OWNER).ToInt64().ToString();
                    var root = windows.Find(item => parent.Equals(item["hwnd"]));
                    if (root != null)
                    {
                        a["dialogOf"] = parent;
                        a["pid"] = root["pid"];
                    }
                }
                if (a.ContainsKey("dialogOf"))
                {
                    var dialog = ActiveDialog(a);
                    if (dialog != IntPtr.Zero)
                    {
                        var info = Info(dialog);
                        info["dialogOf"] = Str(a, "dialogOf");
                        windows.Add(info);
                    }
                }
                return windows;
            case "windows.focus": return Focus(Hwnd(a));
            case "windows.minimize": ShowWindow(Hwnd(a), SW_MINIMIZE); return Info(Hwnd(a));
            case "windows.maximize": ShowWindow(Hwnd(a), SW_MAXIMIZE); return Info(Hwnd(a));
            case "windows.restore": ShowWindow(Hwnd(a), SW_RESTORE); return Info(Hwnd(a));
            case "windows.close": return Close(Hwnd(a));
            case "windows.arrange": return Arrange(a);
            case "foreground": return Foreground(PidSet(a));
            case "apps.find": return FindApps(Str(a, "name"));
            case "apps.launch": return LaunchApp(Str(a, "path"), Str(a, "target"), a.ContainsKey("args") ? Convert.ToString(a["args"]) : "");
            case "music.search": return OpenMusic(a.ContainsKey("query") ? a["query"] as string : "");
            case "open.url": return OpenUrl(Str(a, "url"));
            case "open.path": return OpenPath(Str(a, "path"));
            case "media": return Media(Str(a, "action"));
            case "volume.get": return Volume.Get();
            case "volume.set": return Volume.Set(Num(a, "level"));
            case "volume.mute": return Volume.Mute(a.ContainsKey("mute") && a["mute"] is bool && (bool)a["mute"]);
            // этап 4б: экран, ввод, буфер обмена (Screen.cs)
            case "screen.capture":
                if (a.ContainsKey("panel"))
                {
                    string edge = Str(a, "panel");
                    if (edge != "top" && edge != "bottom" && edge != "left" && edge != "right") throw new ArgumentException("unknown panel");
                    return Screen4b.Panel(Hwnd(a), edge);
                }
                if (a.ContainsKey("overview") && true.Equals(a["overview"])) return Screen4b.Overview(Hwnd(a));
                return Screen4b.Capture(a.ContainsKey("hwnd") ? Hwnd(a) : IntPtr.Zero, a.ContainsKey("max_w") ? Math.Max(320, Math.Min(1920, (int)Num(a, "max_w"))) : 1280);
            case "screen.read":
                bool frontOnly = a.ContainsKey("foreground") && true.Equals(a["foreground"]);
                if (a.ContainsKey("watchStep"))
                {
                    if (!frontOnly || Str(a, "mode") != "a11y" || !a.ContainsKey("pid") || Convert.ToInt32(a["pid"]) <= 0)
                        throw new ArgumentException("step requires foreground");
                    // Ожидание выполняется в отдельном короткоживущем процессе.
                    var kind = Str(a, "watchStep");
                    if (kind == "dialog")
                    {
                        var dialog = ActiveDialog(a);
                        if (dialog == IntPtr.Zero || dialog.ToInt64().ToString() != Str(a, "hwnd")) return new { changed = false };
                        var owner = HwndOf(Str(a, "dialogOf"), Convert.ToInt32(a["pid"]), PidSet(a));
                        for (int i = 0; i < 100; i++)
                        {
                            if (GetForegroundWindow() == owner) return new { changed = !IsWindowVisible(dialog) };
                            if (ActiveDialog(a) != dialog) break;
                            Thread.Sleep(250);
                        }
                        return new { changed = false };
                    }
                    if (kind != "status" && kind != "tabs" && kind != "both") throw new ArgumentException("unknown step");
                    var target = Hwnd(a);
                    bool changed = Screen4b.WaitStep(target, kind);
                    return new { changed = changed && Hwnd(a) == target };
                }
                if (a.ContainsKey("dialogOf"))
                {
                    var dialog = ActiveDialog(a);
                    if (!frontOnly || Str(a, "mode") != "a11y" || dialog == IntPtr.Zero || dialog.ToInt64().ToString() != Str(a, "hwnd"))
                        throw new ArgumentException("dialog changed");
                    var fields = a.ContainsKey("area") ? Screen4b.InspectArea(dialog, Str(a, "area"), false)
                        : Screen4b.ReadA11y(dialog, 400, true, true, true);
                    if (ActiveDialog(a) != dialog) throw new ArgumentException("dialog changed");
                    return fields;
                }
                if (a.ContainsKey("area"))
                {
                    string mode = Str(a, "mode");
                    if (!frontOnly || (mode != "a11y" && mode != "ocr")) throw new ArgumentException("area requires foreground");
                    return Screen4b.InspectArea(Hwnd(a), Str(a, "area"), mode == "ocr");
                }
                return Str(a, "mode") == "ocr" ? Screen4b.ReadOcr(Hwnd(a), frontOnly) : (object)Screen4b.ReadA11y(Hwnd(a), 400, frontOnly,
                    frontOnly && a.ContainsKey("commands") && true.Equals(a["commands"]),
                    layout: frontOnly && a.ContainsKey("layout") && true.Equals(a["layout"]),
                    outcomes: frontOnly && a.ContainsKey("outcomes") && true.Equals(a["outcomes"]));
            case "ui.at": return Screen4b.At((int)Num(a, "x"), (int)Num(a, "y"));
            case "input.type": return Screen4b.Type(Hwnd(a), Str(a, "text"));
            case "deliver.type": return Screen4b.Deliver(Hwnd(a), Str(a, "text"), Str(a, "process"), a.ContainsKey("secret") && a["secret"] is bool && (bool)a["secret"], a.ContainsKey("human") && a["human"] is bool && (bool)a["human"]);
            case "deliver.enter": return Screen4b.DeliverEnter(Hwnd(a), Str(a, "process"));
            case "input.hotkey": return Screen4b.Hotkey(Hwnd(a), Str(a, "keys"));
            case "input.click": return Screen4b.Click(Hwnd(a), (int)Num(a, "x"), (int)Num(a, "y"), a.ContainsKey("button") ? Convert.ToString(a["button"]) : "left", a.ContainsKey("double") && a["double"] is bool && (bool)a["double"],
                a.ContainsKey("expect_name") ? Convert.ToString(a["expect_name"]) : null, a.ContainsKey("expect_type") ? Convert.ToString(a["expect_type"]) : null);
            case "telegram.open": return TelegramApp.Open(Hwnd(a), a.ContainsKey("chat") ? a["chat"] as string : "");
            case "telegram.save": return TelegramApp.Save(Hwnd(a), Str(a, "text"));
            case "telegram.send": return TelegramApp.Send(Hwnd(a), Str(a, "chat"), Str(a, "text"));
            case "input.scroll": return Screen4b.Scroll(Hwnd(a), Str(a, "direction"), (int)Num(a, "amount"));
            case "pointer.move": return RemoteInput.Move((int)Num(a, "x"), (int)Num(a, "y"));
            case "pointer.down": return RemoteInput.ButtonDown((int)Num(a, "button"));
            case "pointer.up": return RemoteInput.ButtonUp((int)Num(a, "button"));
            case "pointer.wheel": return RemoteInput.Wheel((int)Num(a, "delta"));
            case "key.event": return RemoteInput.KeyEvent(Str(a, "key"), a.ContainsKey("down") && a["down"] is bool && (bool)a["down"]);
            case "text.unicode": return RemoteInput.Text(Str(a, "text"));
            case "input.release": return RemoteInput.ReleaseAll();
            case "clipboard.read": return Screen4b.ClipRead();
            case "mouse.wait_click": return Screen4b.WaitClick(Hwnd(a), a["winRect"] as System.Collections.ArrayList, a["rect"] as System.Collections.ArrayList, (int)Num(a, "timeout_ms"));
            case "clipboard.write": return Screen4b.ClipWrite(a.ContainsKey("text") ? Convert.ToString(a["text"]) : "");
            default: throw new ArgumentException("unknown op: " + op);
        }
    }

    // ---------- аргументы ----------
    static string Str(Dictionary<string, object> a, string k)
    {
        object v;
        if (!a.TryGetValue(k, out v) || !(v is string) || ((string)v).Length == 0) throw new ArgumentException(k + " required");
        return (string)v;
    }
    static double Num(Dictionary<string, object> a, string k)
    {
        object v;
        if (!a.TryGetValue(k, out v)) throw new ArgumentException(k + " required");
        return Convert.ToDouble(v);
    }
    /** Окно по id. Если передан pid — окно должно принадлежать тому же процессу, что был на карточке
     *  (id окна мог освободиться и достаться другому окну), и не принадлежать самому Ywon. */
    static IntPtr Hwnd(Dictionary<string, object> a) { return HwndOf(Str(a, "hwnd"), a.ContainsKey("pid") ? Convert.ToInt32(a["pid"]) : -1, PidSet(a)); }
    static IntPtr HwndOf(string s, int pid, HashSet<int> exclude)
    {
        long h;
        if (!long.TryParse(s, out h) || h <= 0) throw new ArgumentException("bad hwnd");
        var w = new IntPtr(h);
        if (!IsWindow(w) || !IsTopLevelAppWindow(w)) throw new ArgumentException("window not found");
        uint real; GetWindowThreadProcessId(w, out real);
        if (exclude.Contains((int)real) || (pid >= 0 && pid != (int)real)) throw new ArgumentException("window changed after confirmation");
        return w;
    }
    static HashSet<int> PidSet(Dictionary<string, object> a)
    {
        var set = new HashSet<int>();
        object v;
        if (a.TryGetValue("exclude_pids", out v) && v is System.Collections.ArrayList)
            foreach (var x in (System.Collections.ArrayList)v) set.Add(Convert.ToInt32(x));
        return set;
    }

    // ---------- окна ----------
    static bool IsTopLevelAppWindow(IntPtr h)
    {
        if (!IsWindowVisible(h) || GetWindow(h, GW_OWNER) != IntPtr.Zero) return false;
        long ex = GetWindowLongPtr(h, GWL_EXSTYLE).ToInt64();
        if ((ex & WS_EX_TOOLWINDOW) != 0) return false;
        int cloaked = 0;
        if (DwmGetWindowAttribute(h, DWMWA_CLOAKED, out cloaked, 4) == 0 && cloaked != 0) return false;
        return GetWindowTextLength(h) > 0;
    }

    // Только для сопровождения. HwndOf, ввод, фокус, снимки и обычный список окон
    // по-прежнему не принимают дочерние диалоги.
    static IntPtr ActiveDialog(Dictionary<string, object> a)
    {
        int pid = Convert.ToInt32(a["pid"]);
        if (pid <= 0) throw new ArgumentException("owner process required");
        var owner = HwndOf(Str(a, "dialogOf"), pid, PidSet(a));
        var h = GetForegroundWindow();
        if (h == IntPtr.Zero || GetWindow(h, GW_OWNER) != owner || !IsWindowVisible(h) || IsIconic(h)) return IntPtr.Zero;
        uint real; GetWindowThreadProcessId(h, out real);
        var cls = new StringBuilder(64); GetClassName(h, cls, cls.Capacity);
        int cloaked;
        if (real != (uint)pid || cls.ToString() != "#32770" || (GetWindowLongPtr(h, GWL_EXSTYLE).ToInt64() & WS_EX_TOOLWINDOW) != 0 ||
            DwmGetWindowAttribute(h, DWMWA_CLOAKED, out cloaked, 4) != 0 || cloaked != 0) return IntPtr.Zero;
        return h;
    }

    static Dictionary<string, object> Info(IntPtr h)
    {
        var sb = new StringBuilder(512);
        GetWindowText(h, sb, sb.Capacity);
        uint pid; GetWindowThreadProcessId(h, out pid);
        string proc = "";
        try { proc = Process.GetProcessById((int)pid).ProcessName; } catch { }
        RECT r; GetWindowRect(h, out r);
        var cls = new StringBuilder(64); GetClassName(h, cls, cls.Capacity);
        return new Dictionary<string, object> {
            { "hwnd", h.ToInt64().ToString() }, { "title", sb.ToString() }, { "process", proc }, { "pid", (int)pid }, { "class", cls.ToString() },
            { "minimized", IsIconic(h) }, { "maximized", IsZoomed(h) }, { "active", GetForegroundWindow() == h },
            { "rect", new[] { r.Left, r.Top, r.Right - r.Left, r.Bottom - r.Top } },
        };
    }

    static List<Dictionary<string, object>> ListWindows(HashSet<int> exclude)
    {
        var list = new List<Dictionary<string, object>>();
        EnumWindows((h, _) =>
        {
            if (!IsTopLevelAppWindow(h)) return true;
            uint pid; GetWindowThreadProcessId(h, out pid);
            if (exclude.Contains((int)pid)) return true;
            var sb = new StringBuilder(64); GetClassName(h, sb, sb.Capacity);
            var cls = sb.ToString();
            if (cls == "Progman" || cls == "WorkerW" || cls == "Shell_TrayWnd") return true;
            list.Add(Info(h));
            return true;
        }, IntPtr.Zero);
        return list;
    }

    static object Focus(IntPtr h)
    {
        if (IsIconic(h)) ShowWindow(h, SW_RESTORE);
        // Windows не даёт фоновому процессу забрать фокус: короткое нажатие Alt снимает запрет.
        bool ok = GetForegroundWindow() == h;
        if (!ok) { keybd_event(0x12, 0, 0, UIntPtr.Zero); keybd_event(0xE8, 0, 0, UIntPtr.Zero); keybd_event(0xE8, 0, 2, UIntPtr.Zero); keybd_event(0x12, 0, 2, UIntPtr.Zero); ok = SetForegroundWindow(h); }
        return new Dictionary<string, object> { { "focused", ok && GetForegroundWindow() == h }, { "window", Info(h) } };
    }

    static object Close(IntPtr h)
    {
        var info = Info(h);
        PostMessage(h, WM_CLOSE, IntPtr.Zero, IntPtr.Zero);
        for (int i = 0; i < 20 && IsWindow(h) && IsWindowVisible(h); i++) Thread.Sleep(100);
        bool closed = !IsWindow(h) || !IsWindowVisible(h);
        return new Dictionary<string, object> { { "closed", closed }, { "window", info },
            { "note", closed ? "" : "The window is still open: the program may be asking to save changes." } };
    }

    static object Arrange(Dictionary<string, object> a)
    {
        object v;
        if (!a.TryGetValue("hwnds", out v) || !(v is System.Collections.ArrayList)) throw new ArgumentException("hwnds required");
        var hs = new List<IntPtr>();
        foreach (var x in (System.Collections.ArrayList)v)
        {
            var d = x as Dictionary<string, object>;
            if (d == null) throw new ArgumentException("hwnds: [{hwnd, pid}]");
            hs.Add(HwndOf(Convert.ToString(d["hwnd"]), Convert.ToInt32(d["pid"]), PidSet(a)));
        }
        if (hs.Count == 0 || hs.Count > 9) throw new ArgumentException("1..9 windows");
        var mi = new MONITORINFO { cbSize = Marshal.SizeOf(typeof(MONITORINFO)) };
        GetMonitorInfo(MonitorFromWindow(hs[0], MONITOR_DEFAULTTONEAREST), ref mi);
        var wa = mi.rcWork;
        int cols = (int)Math.Ceiling(Math.Sqrt(hs.Count)), rows = (int)Math.Ceiling(hs.Count / (double)cols);
        if (hs.Count == 2) { cols = 2; rows = 1; }
        int w = (wa.Right - wa.Left) / cols, hgt = (wa.Bottom - wa.Top) / rows;
        for (int i = 0; i < hs.Count; i++)
        {
            ShowWindow(hs[i], SW_RESTORE);
            SetWindowPos(hs[i], IntPtr.Zero, wa.Left + (i % cols) * w, wa.Top + (i / cols) * hgt, w, hgt, SWP_NOZORDER | SWP_NOACTIVATE);
        }
        return hs.Select(Info).ToList();
    }

    static object Foreground(HashSet<int> exclude)
    {
        var h = GetForegroundWindow();
        if (h == IntPtr.Zero) return new Dictionary<string, object> { { "fullscreen", false } };
        uint pid; GetWindowThreadProcessId(h, out pid);
        var sb = new StringBuilder(64); GetClassName(h, sb, sb.Capacity);
        var cls = sb.ToString();
        if (exclude.Contains((int)pid) || cls == "Progman" || cls == "WorkerW" || cls == "Shell_TrayWnd")
            return new Dictionary<string, object> { { "fullscreen", false } };
        RECT r; GetWindowRect(h, out r);
        var mi = new MONITORINFO { cbSize = Marshal.SizeOf(typeof(MONITORINFO)) };
        GetMonitorInfo(MonitorFromWindow(h, MONITOR_DEFAULTTONEAREST), ref mi);
        var m = mi.rcMonitor;
        bool full = r.Left <= m.Left && r.Top <= m.Top && r.Right >= m.Right && r.Bottom >= m.Bottom;
        return new Dictionary<string, object> { { "fullscreen", full }, { "monitor", new[] { m.Left, m.Top, m.Right - m.Left, m.Bottom - m.Top } } };
    }

    // ---------- программы ----------
    /** Поиск только среди ярлыков меню «Пуск», App Paths (только HKLM — туда пишет установщик с правами администратора)
     *  и встроенных программ Windows. Для ярлыка сразу узнаём, что он запускает на самом деле: это видно на карточке. */
    static List<Dictionary<string, object>> FindApps(string name)
    {
        var q = name.Trim().ToLowerInvariant();
        if (q.Length < 2 || q.Length > 80) throw new ArgumentException("name 2..80 chars");
        // Ярлыки встроенных программ в «Пуске» названы по-английски, а человек говорит по-русски.
        string alias;
        if (RuAlias.TryGetValue(q, out alias)) q = alias;
        var found = new Dictionary<string, Dictionary<string, object>>(StringComparer.OrdinalIgnoreCase);
        Action<string, string, int> add = (label, path, score) =>
        {
            Dictionary<string, object> cur;
            if (found.TryGetValue(path, out cur) && (int)cur["score"] >= score) return;
            var t = Resolve(path);
            if (t == null) return; // ярлык на оболочку или скрипт — такое агенту не показываем
            found[path] = new Dictionary<string, object> { { "name", label }, { "path", path }, { "score", score }, { "target", t.Item1 }, { "args", t.Item2 } };
        };
        Func<string, int> scoreOf = (label) =>
        {
            var l = label.ToLowerInvariant();
            return l == q ? 100 : l.StartsWith(q) ? 80 : l.Split(' ', '-', '_', '.').Any(p => p.StartsWith(q)) ? 60 : l.Contains(q) ? 40 : 0;
        };
        foreach (var root in StartMenuRoots())
        {
            if (!Directory.Exists(root)) continue;
            IEnumerable<string> files;
            try { files = Directory.EnumerateFiles(root, "*.lnk", SearchOption.AllDirectories).ToList(); } catch { continue; }
            foreach (var f in files)
            {
                var label = Path.GetFileNameWithoutExtension(f);
                var low = label.ToLowerInvariant();
                if (low.Contains("uninstall") || low.Contains("удален") || low.Contains("деинстал")) continue;
                int s = scoreOf(label);
                if (s > 0) add(label, f, s);
            }
        }
        // Приложения Microsoft Store ярлыков в папках «Пуска» не имеют. Их список медленнее, поэтому только когда точного ярлыка нет.
        if (!found.Values.Any(x => (int)x["score"] >= 80)) foreach (var kv in StoreApps())
        {
            int s = scoreOf(kv.Value);
            if (s > 0) found[StorePrefix + kv.Key] = new Dictionary<string, object> { { "name", kv.Value }, { "path", StorePrefix + kv.Key }, { "score", s }, { "target", StoreTarget }, { "args", kv.Key } };
        }
        foreach (var kv in MachineAppPaths())
        {
            int s = scoreOf(kv.Key);
            if (s > 0) add(kv.Key, kv.Value, s - 5);
        }
        foreach (var kv in BuiltinApps())
        {
            int s = scoreOf(kv.Key);
            if (s > 0) add(kv.Key, kv.Value, s - 5);
        }
        return found.Values.OrderByDescending(x => (int)x["score"]).ThenBy(x => ((string)x["name"]).Length).Take(8).ToList();
    }

    static readonly Dictionary<string, string> RuAlias = new Dictionary<string, string> {
        { "блокнот", "notepad" }, { "калькулятор", "calc" }, { "пэйнт", "mspaint" }, { "паинт", "mspaint" },
        { "проводник", "explorer" }, { "диспетчер задач", "taskmgr" }, { "ножницы", "snippingtool" }, { "таблица символов", "charmap" },
    };

    static IEnumerable<string> StartMenuRoots()
    {
        yield return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonStartMenu), "Programs");
        yield return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.StartMenu), "Programs");
    }

    const string StorePrefix = "shell:AppsFolder\\", StoreTarget = "(приложение Windows)";
    /** Терминалы и среды скриптов из Store — как ShellHosts: Ywon их не запускает. */
    static readonly System.Text.RegularExpressions.Regex StoreShells = new System.Text.RegularExpressions.Regex(
        "terminal|powershell|python|ubuntu|debian|kali|suse|fedora|linux|nodejs", System.Text.RegularExpressions.RegexOptions.IgnoreCase);
    static readonly System.Text.RegularExpressions.Regex StoreId = new System.Text.RegularExpressions.Regex(@"^[A-Za-z0-9.\-]+_[a-z0-9]{13}![A-Za-z0-9._\-]+$");
    /** Установленные приложения Store: идентификатор → название. Классические программы сюда не попадают. */
    static Dictionary<string, string> StoreApps()
    {
        var d = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        try
        {
            dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("Shell.Application"));
            foreach (dynamic item in shell.NameSpace("shell:AppsFolder").Items())
            {
                string id = item.Path, name = item.Name;
                if (id != null && name != null && StoreId.IsMatch(id) && !StoreShells.IsMatch(id) && !StoreShells.IsMatch(name)) d[id] = name;
            }
        }
        catch { }
        return d;
    }

    static Dictionary<string, string> BuiltinApps()
    {
        var d = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        var sys = Environment.GetFolderPath(Environment.SpecialFolder.System);
        foreach (var b in new[] { "notepad", "calc", "mspaint", "taskmgr", "write", "charmap", "snippingtool" }) d[b] = Path.Combine(sys, b + ".exe");
        d["explorer"] = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "explorer.exe");
        return d;
    }

    static Dictionary<string, string> MachineAppPaths()
    {
        var d = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        try
        {
            using (var k = Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"))
                if (k != null) foreach (var sub in k.GetSubKeyNames())
                    using (var e = k.OpenSubKey(sub))
                    {
                        var p = e == null ? null : e.GetValue("") as string;
                        if (string.IsNullOrEmpty(p)) continue;
                        try { p = Path.GetFullPath(Environment.ExpandEnvironmentVariables(p.Trim('"'))); } catch { continue; }
                        if (File.Exists(p)) d[Path.GetFileNameWithoutExtension(sub)] = p;
                    }
        }
        catch { }
        return d;
    }

    /** Оболочки и хосты скриптов: ярлык на них — это запуск произвольной команды, а не программы. */
    static readonly HashSet<string> ShellHosts = new HashSet<string>(StringComparer.OrdinalIgnoreCase) {
        "cmd", "powershell", "pwsh", "powershell_ise", "wscript", "cscript", "mshta", "rundll32", "regsvr32", "msiexec", "bash", "wsl",
        "wslhost", "python", "pythonw", "py", "pyw", "node", "java", "javaw", "conhost", "schtasks", "reg", "regedit", "certutil",
        "bitsadmin", "msbuild", "installutil", "regasm", "regsvcs", "cmstp", "forfiles", "hh", "control", "sc", "netsh", "wmic",
    };

    /** Что запустится на самом деле: (путь программы, аргументы). null — запуск оболочки или скрипта, такое не запускаем. */
    static Tuple<string, string> Resolve(string path)
    {
        string target = path, args = "";
        if (path.EndsWith(".lnk", StringComparison.OrdinalIgnoreCase))
        {
            try
            {
                var shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
                dynamic lnk = shell.GetType().InvokeMember("CreateShortcut", System.Reflection.BindingFlags.InvokeMethod, null, shell, new object[] { path });
                target = (string)lnk.TargetPath ?? "";
                args = ((string)lnk.Arguments ?? "").Trim();
                Marshal.FinalReleaseComObject(lnk); Marshal.FinalReleaseComObject(shell);
            }
            catch { return null; }
            // Ярлык без пути программы (приложения Microsoft Store) — запускает сама оболочка Windows по своему идентификатору.
            if (target.Length == 0) return Tuple.Create("(приложение Windows)", args);
        }
        var exe = Path.GetFileNameWithoutExtension(target);
        var ext = Path.GetExtension(target);
        if (ShellHosts.Contains(exe)) return null;
        if (path != target && !File.Exists(target) && !Directory.Exists(target)) return null; // программу удалили, а ярлык остался
        if (!string.Equals(ext, ".exe", StringComparison.OrdinalIgnoreCase) && Directory.Exists(target) == false) return null; // ярлык на .bat, .ps1, документ — не программа
        return Tuple.Create(target, args);
    }

    /** Запуск: путь должен быть среди найденного FindApps, а то, что он запускает, — совпадать с показанным на карточке. */
    static object LaunchApp(string path, string expectTarget, string expectArgs)
    {
        if (path.StartsWith(StorePrefix, StringComparison.OrdinalIgnoreCase))
        {
            var id = path.Substring(StorePrefix.Length);
            if (!StoreId.IsMatch(id) || !StoreApps().ContainsKey(id)) throw new ArgumentException("not a known application");
            if (expectTarget != StoreTarget || expectArgs != id) throw new ArgumentException("the shortcut changed after confirmation");
            Process.Start(new ProcessStartInfo("explorer.exe", StorePrefix + id) { UseShellExecute = false });
            return new Dictionary<string, object> { { "started", true }, { "pid", 0 } };
        }
        var full = Path.GetFullPath(path);
        bool allowed = (StartMenuRoots().Any(r => full.StartsWith(Path.GetFullPath(r) + "\\", StringComparison.OrdinalIgnoreCase)) && full.EndsWith(".lnk", StringComparison.OrdinalIgnoreCase))
            || MachineAppPaths().Values.Contains(full, StringComparer.OrdinalIgnoreCase)
            || BuiltinApps().Values.Contains(full, StringComparer.OrdinalIgnoreCase);
        if (!allowed || !File.Exists(full)) throw new ArgumentException("not a known application");
        var t = Resolve(full);
        if (t == null) throw new ArgumentException("this shortcut starts a shell or a script");
        // Ярлык подменили, пока человек смотрел на карточку, — не запускаем.
        if (!string.Equals(t.Item1, expectTarget, StringComparison.OrdinalIgnoreCase) || t.Item2 != expectArgs)
            throw new ArgumentException("the shortcut changed after confirmation");
        var p = Process.Start(new ProcessStartInfo(full) { UseShellExecute = true });
        return new Dictionary<string, object> { { "started", true }, { "pid", p == null ? 0 : p.Id } };
    }

    /** Поиск музыки по словам человека. Адрес собирается здесь: чужую схему или ссылку передать нельзя. */
    static object OpenMusic(string query)
    {
        var q = (query ?? "").Trim();
        if (q.Length > 120) throw new ArgumentException("query up to 120 chars");
        var e = Uri.EscapeDataString(q);
        bool spotify = false;
        try { using (var k = Registry.ClassesRoot.OpenSubKey(@"spotify\shell\open\command")) spotify = k != null; } catch { }
        var url = spotify ? (q.Length > 0 ? "spotify:search:" + e : "spotify:")
            : q.Length > 0 ? "https://www.youtube.com/results?search_query=" + e : "https://music.youtube.com/";
        Process.Start(new ProcessStartInfo(url) { UseShellExecute = true });
        return new Dictionary<string, object> { { "where", spotify ? "spotify" : "youtube" } };
    }

    static object OpenUrl(string url)
    {
        Uri u;
        if (url.Length > 2048 || !Uri.TryCreate(url, UriKind.Absolute, out u) || (u.Scheme != "http" && u.Scheme != "https"))
            throw new ArgumentException("only http(s) links");
        Process.Start(new ProcessStartInfo(u.AbsoluteUri) { UseShellExecute = true });
        return new Dictionary<string, object> { { "opened", u.AbsoluteUri } };
    }

    /** Открывать можно только документы, картинки, звук и видео. Всё остальное может оказаться кодом
     *  через ассоциацию файла (.py, .chm, .rdp, макросы Office…), поэтому список — разрешающий, а не запрещающий. */
    public static readonly HashSet<string> Documents = new HashSet<string>(StringComparer.OrdinalIgnoreCase) {
        ".pdf", ".txt", ".md", ".rtf", ".odt", ".ods", ".odp", ".docx", ".xlsx", ".pptx", ".csv", ".epub", ".djvu",
        ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff", ".heic",
        ".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac", ".mp4", ".mkv", ".avi", ".mov", ".webm", ".wmv",
    };
    static object OpenPath(string path)
    {
        // Только локальные пути: без сетевых (\\server), устройств (\\?\), потоков файла (a.txt:stream) и переменных (%X%).
        if (path.StartsWith(@"\\") || path.StartsWith("//") || path.IndexOf(':', Math.Min(2, path.Length)) >= 0 || path.Contains("%"))
            throw new ArgumentException("local paths only");
        var full = Path.GetFullPath(path);
        if (full.StartsWith(@"\\")) throw new ArgumentException("local paths only");
        if (Directory.Exists(full))
        {
            // «Папка.{CLSID}» открывает не папку, а объект оболочки (панель управления и т. п.).
            if (full.Contains("{")) throw new ArgumentException("special shell folders cannot be opened");
            Process.Start(new ProcessStartInfo("explorer.exe", "\"" + full + "\"") { UseShellExecute = false });
            return new Dictionary<string, object> { { "opened", full }, { "kind", "folder" } };
        }
        if (!File.Exists(full)) throw new ArgumentException("path not found");
        if (!Documents.Contains(Path.GetExtension(full)) || (File.GetAttributes(full) & FileAttributes.ReparsePoint) != 0)
            throw new ArgumentException("only documents, pictures, music and video can be opened; use launch for applications");
        Process.Start(new ProcessStartInfo(full) { UseShellExecute = true });
        return new Dictionary<string, object> { { "opened", full }, { "kind", "file" } };
    }

    // ---------- медиа ----------
    static object Media(string action)
    {
        byte vk;
        switch (action)
        {
            case "play_pause": vk = 0xB3; break;
            case "next": vk = 0xB0; break;
            case "previous": vk = 0xB1; break;
            case "stop": vk = 0xB2; break;
            default: throw new ArgumentException("media action: play_pause|next|previous|stop");
        }
        keybd_event(vk, 0, KEYEVENTF_EXTENDEDKEY, UIntPtr.Zero);
        keybd_event(vk, 0, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP, UIntPtr.Zero);
        return new Dictionary<string, object> { { "sent", action } };
    }

    // ---------- WinAPI ----------
    const int SW_MINIMIZE = 6, SW_MAXIMIZE = 3, SW_RESTORE = 9;
    const uint GW_OWNER = 4, WM_CLOSE = 0x0010, SWP_NOZORDER = 0x0004, SWP_NOACTIVATE = 0x0010, MONITOR_DEFAULTTONEAREST = 2;
    const int GWL_EXSTYLE = -20, DWMWA_CLOAKED = 14;
    const long WS_EX_TOOLWINDOW = 0x00000080;
    const byte VK_MENU = 0x12;
    const uint KEYEVENTF_EXTENDEDKEY = 0x1, KEYEVENTF_KEYUP = 0x2;
    [StructLayout(LayoutKind.Sequential)] struct RECT { public int Left, Top, Right, Bottom; }
    [StructLayout(LayoutKind.Sequential)] struct MONITORINFO { public int cbSize; public RECT rcMonitor, rcWork; public uint dwFlags; }
    delegate bool EnumProc(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc f, IntPtr l);
    [DllImport("user32.dll")] static extern bool IsWindow(IntPtr h);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr h);
    [DllImport("user32.dll")] static extern bool IsZoomed(IntPtr h);
    [DllImport("user32.dll")] static extern IntPtr GetWindow(IntPtr h, uint cmd);
    [DllImport("user32.dll", EntryPoint = "GetWindowLongPtrW")] static extern IntPtr GetWindowLongPtr(IntPtr h, int i);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
    [DllImport("user32.dll")] static extern int GetWindowTextLength(IntPtr h);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr h, out RECT r);
    [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr h, int cmd);
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern bool PostMessage(IntPtr h, uint msg, IntPtr w, IntPtr l);
    [DllImport("user32.dll")] static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y, int cx, int cy, uint f);
    [DllImport("user32.dll")] static extern IntPtr MonitorFromWindow(IntPtr h, uint f);
    [DllImport("user32.dll")] static extern bool GetMonitorInfo(IntPtr m, ref MONITORINFO mi);
    [DllImport("user32.dll")] static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
    [DllImport("user32.dll")] static extern bool SetProcessDpiAwarenessContext(IntPtr ctx);
    [DllImport("dwmapi.dll")] static extern int DwmGetWindowAttribute(IntPtr h, int attr, out int v, int size);
}

/** Громкость основного устройства вывода через Core Audio (IAudioEndpointVolume). */
static class Volume
{
    [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")] class MMDeviceEnumerator { }
    [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMMDeviceEnumerator { int NotImpl1(); [PreserveSig] int GetDefaultAudioEndpoint(int flow, int role, out IMMDevice dev); }
    [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMMDevice { [PreserveSig] int Activate(ref Guid iid, int ctx, IntPtr p, [MarshalAs(UnmanagedType.IUnknown)] out object o); }
    [ComImport, Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IAudioEndpointVolume
    {
        int RegisterControlChangeNotify(IntPtr p); int UnregisterControlChangeNotify(IntPtr p); int GetChannelCount(out int c);
        int SetMasterVolumeLevel(float db, ref Guid ctx); int SetMasterVolumeLevelScalar(float lvl, ref Guid ctx);
        int GetMasterVolumeLevel(out float db); int GetMasterVolumeLevelScalar(out float lvl);
        int SetChannelVolumeLevel(uint ch, float db, ref Guid ctx); int SetChannelVolumeLevelScalar(uint ch, float lvl, ref Guid ctx);
        int GetChannelVolumeLevel(uint ch, out float db); int GetChannelVolumeLevelScalar(uint ch, out float lvl);
        int SetMute([MarshalAs(UnmanagedType.Bool)] bool mute, ref Guid ctx); int GetMute([MarshalAs(UnmanagedType.Bool)] out bool mute);
    }

    static IAudioEndpointVolume Endpoint()
    {
        var en = (IMMDeviceEnumerator)new MMDeviceEnumerator();
        IMMDevice dev;
        Marshal.ThrowExceptionForHR(en.GetDefaultAudioEndpoint(0, 1, out dev));
        var iid = typeof(IAudioEndpointVolume).GUID;
        object o;
        Marshal.ThrowExceptionForHR(dev.Activate(ref iid, 23, IntPtr.Zero, out o));
        return (IAudioEndpointVolume)o;
    }

    static Dictionary<string, object> State(IAudioEndpointVolume v)
    {
        float lvl; bool mute;
        v.GetMasterVolumeLevelScalar(out lvl); v.GetMute(out mute);
        return new Dictionary<string, object> { { "level", (int)Math.Round(lvl * 100) }, { "muted", mute } };
    }

    public static object Get() { return State(Endpoint()); }
    public static object Set(double level)
    {
        if (double.IsNaN(level) || level < 0 || level > 100) throw new ArgumentException("level 0..100");
        var v = Endpoint(); var g = Guid.Empty;
        v.SetMasterVolumeLevelScalar((float)(level / 100.0), ref g);
        return State(v);
    }
    public static object Mute(bool mute) { var v = Endpoint(); var g = Guid.Empty; v.SetMute(mute, ref g); return State(v); }
}
