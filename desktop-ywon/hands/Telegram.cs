// Telegram Desktop одним действием (22.12.2026): открыть «Избранное» или чат, записать или отправить текст.
// Перед каждым нажатием проверяется, что впереди то же окно и открыт нужный чат: имя чата Telegram пишет в заголовке окна.
// Не уверены — ничего не отправляем.
using System;
using System.Collections.Generic;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Automation;

static class TelegramApp
{
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder s, int n);

    static readonly HashSet<string> Saved = new HashSet<string>(StringComparer.OrdinalIgnoreCase) { "избранное", "saved messages", "збережене", "збережені повідомлення" };

    static string Plain(string s) { return Regex.Replace(s ?? "", @"\p{Cf}", "").Trim(); }
    /** «Избранное @ Женя (786)» → «Избранное». */
    static string Chat(IntPtr h)
    {
        var b = new StringBuilder(512); GetWindowText(h, b, b.Capacity);
        var t = Regex.Replace(Plain(b.ToString()), @"\s*[–-]?\s*\(\d+\)$", "");
        int at = t.LastIndexOf(" @ ", StringComparison.Ordinal);
        return (at > 0 ? t.Substring(0, at) : t).Trim();
    }
    static bool Wait(Func<bool> ok, int ms)
    {
        for (int i = 0; i < ms / 50; i++) { if (ok()) return true; Thread.Sleep(50); }
        return ok();
    }
    static void Check(IntPtr h)
    {
        Screen4b.CheckTarget(h, true);
        if (!string.Equals(Screen4b.ProcName(h), "telegram", StringComparison.OrdinalIgnoreCase)) throw new ArgumentException("not a Telegram window");
    }

    sealed class Field { public AutomationElement El; public System.Windows.Rect R; }
    static List<Field> Edits(IntPtr h)
    {
        var all = AutomationElement.FromHandle(h).FindAll(TreeScope.Descendants, new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Edit));
        // Поле в Telegram двойное: внешняя рамка всегда отвечает пустым текстом, настоящий текст — у внутреннего поля (у него есть TextPattern).
        object tp;
        return all.Cast<AutomationElement>().Where(e => e.TryGetCurrentPattern(TextPattern.Pattern, out tp)).Select(e => new Field { El = e, R = e.Current.BoundingRectangle }).Where(f => !f.R.IsEmpty && f.R.Width > 20).ToList();
    }
    static string Value(AutomationElement e)
    {
        object v; return e.TryGetCurrentPattern(ValuePattern.Pattern, out v) ? ((ValuePattern)v).Current.Value ?? "" : null;
    }
    static void ClickCenter(IntPtr h, System.Windows.Rect r)
    {
        var w = AutomationElement.FromHandle(h).Current.BoundingRectangle;
        Screen4b.Click(h, (int)(r.X + r.Width / 2 - w.X), (int)(r.Y + r.Height / 2 - w.Y), "left", false, null, null);
    }

    static void OpenSaved(IntPtr h)
    {
        for (int i = 0; i < 2; i++)
        {
            Screen4b.Hotkey(h, "Ctrl+0");
            if (Wait(() => Saved.Contains(Chat(h)), 1500)) return;
            if (i == 0) { Screen4b.Hotkey(h, "Esc"); Thread.Sleep(200); } // поверх чатов могло быть открыто меню или картинка
        }
        throw new InvalidOperationException("telegram_chat: Saved Messages did not open");
    }

    static string Norm(string s) { return Regex.Replace(Plain(s).ToLowerInvariant().Replace('ё', 'е'), @"\s+", " "); }

    /** chat пустой — «Избранное». Иначе поиск: открываем, только если подходит ровно один чат. */
    public static Dictionary<string, object> Open(IntPtr h, string chat)
    {
        Check(h);
        if (string.IsNullOrWhiteSpace(chat) || Saved.Contains(chat.Trim())) { OpenSaved(h); return new Dictionary<string, object> { { "chat", Chat(h) }, { "saved", true } }; }
        var want = Norm(chat);
        if (want.Length < 2 || want.Length > 100 || chat.Any(char.IsControl)) throw new ArgumentException("chat name 2-100 characters");
        Screen4b.Hotkey(h, "Esc");
        var search = Edits(h).OrderBy(f => f.R.Y).ThenByDescending(f => f.R.Width).FirstOrDefault();
        if (search == null) throw new InvalidOperationException("telegram_chat: no search field");
        ClickCenter(h, search.R);
        Screen4b.Hotkey(h, "Ctrl+A");
        Screen4b.Type(h, chat.Trim());
        var hits = new List<KeyValuePair<string, System.Windows.Rect>>();
        int seen = -1;
        for (int i = 0; i < 12; i++) // список дополняется ответом сервера: ждём, пока перестанет меняться
        {
            Thread.Sleep(250);
            hits = Rows(h, search.R).Where(x => Norm(x.Key).StartsWith(want, StringComparison.Ordinal)).ToList();
            if (hits.Count > 0 && hits.Count == seen && i >= 3) break;
            seen = hits.Count;
        }
        // Строка списка — «Имя, время, последнее сообщение…»: наружу отдаём только имя.
        var exact = hits.Where(x => Norm(x.Key) == want || Norm(x.Key).StartsWith(want + ",", StringComparison.Ordinal)).ToList();
        var pick = exact.Count > 0 ? exact : hits;
        if (pick.Count != 1) { ClickCenter(h, search.R); Screen4b.Hotkey(h, "Ctrl+A"); Screen4b.Hotkey(h, "Backspace"); }
        if (pick.Count != 1) return new Dictionary<string, object> { { "chat", null }, { "candidates", pick.Select(x => First(x.Key)).Distinct().Take(5).ToArray() }, { "count", pick.Count } };
        ClickCenter(h, pick[0].Value);
        var name = pick[0].Key;
        if (!Wait(() => { var c = Norm(Chat(h)); return c.Length > 1 && c.StartsWith(want, StringComparison.Ordinal) && Norm(name).StartsWith(c, StringComparison.Ordinal); }, 2500))
            throw new InvalidOperationException("telegram_chat: the chat did not open");
        return new Dictionary<string, object> { { "chat", Chat(h) }, { "saved", false } };
    }
    static string First(string row) { int i = row.IndexOf(','); return i > 0 ? row.Substring(0, i) : row; }

    /** Строки списка чатов под полем поиска (не сообщения справа). */
    static List<KeyValuePair<string, System.Windows.Rect>> Rows(IntPtr h, System.Windows.Rect search)
    {
        var res = new List<KeyValuePair<string, System.Windows.Rect>>();
        var win = AutomationElement.FromHandle(h); var wr = win.Current.BoundingRectangle;
        foreach (AutomationElement list in win.FindAll(TreeScope.Descendants, new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.List)))
        {
            var lr = list.Current.BoundingRectangle;
            if (lr.IsEmpty || lr.X > search.X || lr.Right < search.X) continue;
            foreach (AutomationElement it in list.FindAll(TreeScope.Children, Condition.TrueCondition))
            {
                var r = it.Current.BoundingRectangle;
                if (!r.IsEmpty && r.Y >= search.Bottom - 4 && r.Bottom <= wr.Bottom) res.Add(new KeyValuePair<string, System.Windows.Rect>(Plain(it.Current.Name), r));
            }
        }
        return res;
    }

    public static Dictionary<string, object> Save(IntPtr h, string text)
    {
        Check(h); CheckText(text);
        OpenSaved(h);
        return Post(h, text, () => Saved.Contains(Chat(h)));
    }

    /** chat — имя из заголовка окна, которое человек видел на карточке: открыт другой чат — отказ. */
    public static Dictionary<string, object> Send(IntPtr h, string chat, string text)
    {
        Check(h); CheckText(text);
        if (string.IsNullOrWhiteSpace(chat) || Chat(h) != chat) throw new InvalidOperationException("telegram_chat: another chat is open");
        return Post(h, text, () => Chat(h) == chat);
    }

    static void CheckText(string text)
    {
        if (text.Trim().Length == 0 || text.Length > 2000) throw new ArgumentException("text must be 1-2000 characters");
        foreach (var ch in text) if (ch != '\n' && char.IsControl(ch)) throw new ArgumentException("control characters are not allowed");
    }

    static Dictionary<string, object> Post(IntPtr h, string text, Func<bool> right)
    {
        // Поле сообщения — самое нижнее. Без него (канал только для чтения) печатать нельзя: буквы ушли бы неизвестно куда.
        var all = Edits(h); var wr = AutomationElement.FromHandle(h).Current.BoundingRectangle;
        var box = all.Where(f => f.R.Y > wr.Y + wr.Height / 2).OrderByDescending(f => f.R.Bottom).ThenBy(f => f.R.Width).FirstOrDefault();
        if (box == null || Value(box.El) == null) throw new InvalidOperationException("telegram_chat: no message field");
        if (Value(box.El).Trim().Length > 0) throw new InvalidOperationException("telegram_draft: an unsent draft is in the field");
        ClickCenter(h, box.R);
        int gen = RemoteInput.Generation;
        Func<bool> ok = () => GetForegroundWindow() == h && RemoteInput.Generation == gen && right();
        var lines = text.Trim().Split('\n');
        for (int i = 0; i < lines.Length; i++)
        {
            if (!ok()) throw new InvalidOperationException("telegram_focus: stopped while typing");
            if (i > 0) Screen4b.Hotkey(h, "Shift+Enter"); // просто Enter отправил бы первую строку
            if (lines[i].Length == 0) continue;
            var r = Screen4b.Type(h, lines[i]);
            if (r.ContainsKey("stopped")) throw new InvalidOperationException("telegram_focus: stopped while typing");
        }
        if (!Wait(() => (Value(box.El) ?? "").Trim().Length > 0, 1000)) throw new InvalidOperationException("telegram_sent: the text did not get into the field");
        foreach (var keys in new[] { "Enter", "Ctrl+Enter" }) // в настройках Telegram отправка может быть по Ctrl+Enter
        {
            if (!ok()) throw new InvalidOperationException("telegram_focus: stopped before sending");
            Screen4b.Hotkey(h, keys);
            if (Wait(() => (Value(box.El) ?? "").Trim().Length == 0, 1500)) return new Dictionary<string, object> { { "sent", true }, { "chat", Chat(h) } };
        }
        throw new InvalidOperationException("telegram_sent: the field is not empty after sending");
    }
}
