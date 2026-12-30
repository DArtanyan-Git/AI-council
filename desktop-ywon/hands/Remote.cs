// ywon-hands: ввод для «Экрана ПК с телефона» (D-216, Э1). Абсолютная мышь по экрану, клавиши по имени, юникод-текст — через SendInput.
// Вызывается из Hands.Run только после проверок на стороне Ywon (управление включено, пределы, форма события); здесь — вторая, независимая проверка границ.
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Threading;

static class RemoteInput
{
    const uint KEYEVENTF_EXTENDEDKEY = 0x1, KEYEVENTF_KEYUP = 0x2, KEYEVENTF_UNICODE = 0x4;
    const uint MOUSEEVENTF_LEFTDOWN = 0x2, MOUSEEVENTF_LEFTUP = 0x4, MOUSEEVENTF_RIGHTDOWN = 0x8, MOUSEEVENTF_RIGHTUP = 0x10, MOUSEEVENTF_MIDDLEDOWN = 0x20, MOUSEEVENTF_MIDDLEUP = 0x40, MOUSEEVENTF_WHEEL = 0x800;
    const int MAX_TEXT = 500, MAX_WHEEL = 1200;

    [StructLayout(LayoutKind.Sequential)] struct INPUT { public uint type; public InputUnion U; }
    [StructLayout(LayoutKind.Explicit)] struct InputUnion { [FieldOffset(0)] public MOUSEINPUT mi; [FieldOffset(0)] public KEYBDINPUT ki; }
    [StructLayout(LayoutKind.Sequential)] struct MOUSEINPUT { public int dx, dy; public uint mouseData, dwFlags, time; public IntPtr dwExtraInfo; }
    [StructLayout(LayoutKind.Sequential)] struct KEYBDINPUT { public ushort wVk, wScan; public uint dwFlags, time; public IntPtr dwExtraInfo; }
    [DllImport("user32.dll")] static extern uint SendInput(uint n, INPUT[] inputs, int size);
    [DllImport("user32.dll")] static extern bool SetCursorPos(int x, int y);
    [DllImport("user32.dll")] static extern int GetSystemMetrics(int i);

    // Имена клавиш (KeyboardEvent.key) → виртуальные коды. Только этот список (и буквы/цифры): всё остальное — отказ.
    static readonly Dictionary<string, ushort> Named = new Dictionary<string, ushort> {
        { "Enter", 0x0D }, { "Backspace", 0x08 }, { "Tab", 0x09 }, { "Escape", 0x1B }, { " ", 0x20 }, { "Delete", 0x2E }, { "Insert", 0x2D },
        { "Home", 0x24 }, { "End", 0x23 }, { "PageUp", 0x21 }, { "PageDown", 0x22 }, { "ArrowUp", 0x26 }, { "ArrowDown", 0x28 }, { "ArrowLeft", 0x25 }, { "ArrowRight", 0x27 },
        { "Control", 0xA2 }, { "Alt", 0xA4 }, { "Shift", 0xA0 }, { "Meta", 0x5B },
        { "F1", 0x70 }, { "F2", 0x71 }, { "F3", 0x72 }, { "F4", 0x73 }, { "F5", 0x74 }, { "F6", 0x75 }, { "F7", 0x76 }, { "F8", 0x77 }, { "F9", 0x78 }, { "F10", 0x79 }, { "F11", 0x7A }, { "F12", 0x7B },
    };
    static readonly HashSet<ushort> Extended = new HashSet<ushort> { 0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x26, 0x28, 0x25, 0x27, 0x5B };
    static readonly HashSet<ushort> HeldKeys = new HashSet<ushort>();
    static readonly HashSet<int> HeldButtons = new HashSet<int>();
    static readonly object Gate = new object();
    /** Поколение ввода: растёт при каждом «отпустить всё»; набор текста проверяет его перед каждым знаком и обрывается (остановка показа, выключение управления). */
    static int Gen;
    public static int Generation { get { return Volatile.Read(ref Gen); } }

    static ushort Vk(string name)
    {
        ushort vk;
        if (name != null && Named.TryGetValue(name, out vk)) return vk;
        if (name != null && name.Length == 1)
        {
            char c = char.ToUpperInvariant(name[0]);
            if ((c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9')) return (ushort)c;
        }
        throw new ArgumentException("key not allowed");
    }
    static INPUT Key(ushort vk, ushort scan, uint flags) { return new INPUT { type = 1, U = new InputUnion { ki = new KEYBDINPUT { wVk = vk, wScan = scan, dwFlags = flags } } }; }
    static INPUT Mouse(uint flags, int data) { return new INPUT { type = 0, U = new InputUnion { mi = new MOUSEINPUT { dwFlags = flags, mouseData = unchecked((uint)data) } } }; }
    static void Send(params INPUT[] i) { if (SendInput((uint)i.Length, i, Marshal.SizeOf(typeof(INPUT))) != i.Length) throw new InvalidOperationException("SendInput blocked"); }

    public static object Move(int x, int y)
    {
        int vx = GetSystemMetrics(76), vy = GetSystemMetrics(77), vw = GetSystemMetrics(78), vh = GetSystemMetrics(79);
        if (x < vx || y < vy || x >= vx + vw || y >= vy + vh) throw new ArgumentException("point is outside the screen");
        SetCursorPos(x, y);
        return true;
    }
    static void ButtonFlags(int b, out uint down, out uint up)
    {
        if (b == 0) { down = MOUSEEVENTF_LEFTDOWN; up = MOUSEEVENTF_LEFTUP; }
        else if (b == 1) { down = MOUSEEVENTF_MIDDLEDOWN; up = MOUSEEVENTF_MIDDLEUP; }
        else if (b == 2) { down = MOUSEEVENTF_RIGHTDOWN; up = MOUSEEVENTF_RIGHTUP; }
        else throw new ArgumentException("bad button");
    }
    public static object ButtonDown(int b) { uint d, u; ButtonFlags(b, out d, out u); lock (Gate) { Send(Mouse(d, 0)); HeldButtons.Add(b); } return true; }
    public static object ButtonUp(int b) { uint d, u; ButtonFlags(b, out d, out u); lock (Gate) { Send(Mouse(u, 0)); HeldButtons.Remove(b); } return true; }
    public static object Wheel(int delta)
    {
        if (delta < -MAX_WHEEL || delta > MAX_WHEEL) throw new ArgumentException("wheel delta out of range");
        Send(Mouse(MOUSEEVENTF_WHEEL, delta));
        return true;
    }
    public static object KeyEvent(string name, bool down)
    {
        ushort vk = Vk(name);
        lock (Gate)
        {
            // Ctrl+Alt+Del не передаётся (Windows его и не пропустит, но и не пытаемся).
            if (down && vk == 0x2E && HeldKeys.Contains(0xA2) && HeldKeys.Contains(0xA4)) throw new ArgumentException("Ctrl+Alt+Del is not allowed");
            uint f = (Extended.Contains(vk) ? KEYEVENTF_EXTENDEDKEY : 0) | (down ? 0u : KEYEVENTF_KEYUP);
            Send(Key(vk, 0, f));
            if (down) HeldKeys.Add(vk); else HeldKeys.Remove(vk);
        }
        return true;
    }
    public static object Text(string s)
    {
        if (s == null || s.Length == 0 || s.Length > MAX_TEXT) throw new ArgumentException("text length 1.." + MAX_TEXT);
        foreach (char c in s) if (c < 0x20 && c != '\n' && c != '\t') throw new ArgumentException("control characters are not allowed");
        int g = Generation, typed = 0;
        foreach (char c in s)
        {
            if (Generation != g) break;
            if (c == '\n') { Send(Key(0x0D, 0, 0)); Send(Key(0x0D, 0, KEYEVENTF_KEYUP)); }
            else if (c == '\t') { Send(Key(0x09, 0, 0)); Send(Key(0x09, 0, KEYEVENTF_KEYUP)); }
            else { Send(Key(0, c, KEYEVENTF_UNICODE)); Send(Key(0, c, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)); }
            typed++;
            Thread.Sleep(2);
        }
        return typed;
    }
    /** Отпустить всё нажатое (остановка показа, выключение управления). */
    public static object ReleaseAll()
    {
        Interlocked.Increment(ref Gen);
        lock (Gate)
        {
            foreach (var vk in new List<ushort>(HeldKeys)) { try { Send(Key(vk, 0, KEYEVENTF_KEYUP | (Extended.Contains(vk) ? KEYEVENTF_EXTENDEDKEY : 0u))); } catch { } }
            foreach (var b in new List<int>(HeldButtons)) { uint d, u; ButtonFlags(b, out d, out u); try { Send(Mouse(u, 0)); } catch { } }
            HeldKeys.Clear(); HeldButtons.Clear();
        }
        return true;
    }
}
