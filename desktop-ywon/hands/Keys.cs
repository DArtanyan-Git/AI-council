// ywon-keys.exe — «рация» (28.10.2026): удержание одной выбранной клавиши = говорить с Ywon.
// Следит только за этой клавишей (код в аргументе), остальные нажатия не читает и никуда не передаёт.
// Короткое нажатие (< 250 мс) работает как обычно: клавиша нажимается заново от имени программы (Caps Lock переключается).
// Удержание: клавиша не доходит до Windows — Caps Lock остаётся в прежнем состоянии; в stdout — "down", при отпускании — "up".
// stdin закрыт (Ywon вышел) — программа завершается.
using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

static class Keys
{
    const int WH_KEYBOARD_LL = 13, WM_KEYDOWN = 0x100, WM_KEYUP = 0x101, WM_SYSKEYDOWN = 0x104, WM_SYSKEYUP = 0x105;
    const uint LLKHF_INJECTED = 0x10, KEYEVENTF_EXTENDEDKEY = 0x1, KEYEVENTF_KEYUP = 0x2;
    const int HOLD_MS = 250;

    delegate IntPtr HookProc(int code, IntPtr w, IntPtr l);
    [StructLayout(LayoutKind.Sequential)] struct KBD { public uint vk, scan, flags, time; public IntPtr extra; }
    [DllImport("user32.dll", SetLastError = true)] static extern IntPtr SetWindowsHookEx(int id, HookProc f, IntPtr mod, uint thread);
    [DllImport("user32.dll")] static extern IntPtr CallNextHookEx(IntPtr h, int code, IntPtr w, IntPtr l);
    [DllImport("user32.dll")] static extern int GetMessage(out MSG m, IntPtr h, uint a, uint b);
    [DllImport("kernel32.dll")] static extern IntPtr GetModuleHandle(string name);
    [DllImport("user32.dll")] static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
    [StructLayout(LayoutKind.Sequential)] struct MSG { public IntPtr h; public uint msg; public IntPtr w, l; public uint time; public int x, y; }

    static uint target;
    static bool down, held, extended;
    static Timer timer;
    static readonly object gate = new object();
    static StreamWriter stdout;
    static HookProc proc = Hook; // держим ссылку: иначе сборщик мусора уберёт делегат, и Windows вызовет пустоту

    static int Main(string[] args)
    {
        if (args.Length < 1 || !uint.TryParse(args[0], out target) || target == 0 || target > 254) { Console.Error.WriteLine("usage: ywon-keys <vk>"); return 2; }
        stdout = new StreamWriter(Console.OpenStandardOutput(), new UTF8Encoding(false)) { AutoFlush = true };
        // Ywon закрылся — выходим.
        new Thread(() => { try { while (Console.In.ReadLine() != null) { } } catch { } Environment.Exit(0); }) { IsBackground = true }.Start();
        timer = new Timer(_ => { lock (gate) { if (down && !held) { held = true; Say("down"); } } }, null, Timeout.Infinite, Timeout.Infinite);
        var hook = SetWindowsHookEx(WH_KEYBOARD_LL, proc, GetModuleHandle(null), 0);
        if (hook == IntPtr.Zero) { Console.Error.WriteLine("hook failed " + Marshal.GetLastWin32Error()); return 1; }
        Say("ready");
        MSG m;
        while (GetMessage(out m, IntPtr.Zero, 0, 0) > 0) { }
        return 0;
    }

    static void Say(string s) { try { lock (stdout) stdout.WriteLine(s); } catch { Environment.Exit(0); } }

    static IntPtr Hook(int code, IntPtr w, IntPtr l)
    {
        if (code >= 0)
        {
            var k = (KBD)Marshal.PtrToStructure(l, typeof(KBD));
            if (k.vk == target && (k.flags & LLKHF_INJECTED) == 0)
            {
                int msg = w.ToInt32();
                lock (gate)
                {
                    if (msg == WM_KEYDOWN || msg == WM_SYSKEYDOWN)
                    {
                        if (!down) { down = true; held = false; extended = (k.flags & 1) != 0; timer.Change(HOLD_MS, Timeout.Infinite); }
                        return new IntPtr(1); // и повторы при удержании — тоже не пропускаем
                    }
                    if (msg == WM_KEYUP || msg == WM_SYSKEYUP)
                    {
                        if (!down) return CallNextHookEx(IntPtr.Zero, code, w, l);
                        down = false;
                        timer.Change(Timeout.Infinite, Timeout.Infinite);
                        if (held) { held = false; Say("up"); }
                        else
                        {
                            // Короткое нажатие — обычная клавиша: нажимаем её заново (помечено как программное, крючок пропустит).
                            uint ext = extended ? KEYEVENTF_EXTENDEDKEY : 0;
                            ThreadPool.QueueUserWorkItem(_ => { keybd_event((byte)target, 0, ext, UIntPtr.Zero); keybd_event((byte)target, 0, ext | KEYEVENTF_KEYUP, UIntPtr.Zero); });
                        }
                        return new IntPtr(1);
                    }
                }
            }
        }
        return CallNextHookEx(IntPtr.Zero, code, w, l);
    }
}
