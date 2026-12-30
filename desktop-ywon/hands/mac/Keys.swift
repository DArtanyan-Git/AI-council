// Push-to-talk on a Mac, the counterpart of ywon-keys.exe: prints "down" when the key is held for 250 ms and "up" when it is released.
// A short press works as usual. Only this one key is looked at. Ends together with the program that has started it.
import AppKit

// Codes of Windows -> the key here, and the bit that tells the right one from the left one. Caps Lock reports no release on a Mac,
// so its place is taken by the right Option
let holdKeys: [Int: (code: Int64, bit: UInt64)] = [0x14: (61, 0x40), 0xA5: (61, 0x40), 0xA3: (62, 0x2000), 0x78: (101, 0), 0x13: (113, 0), 0x91: (107, 0)]
let ours: Int64 = 0x79776f6e // marks the press that is repeated here
var hold: (code: Int64, bit: UInt64) = (61, 0x40)
var isDown = false, isHeld = false, tap: CFMachPort?, holdTimer: DispatchWorkItem?

func tell(_ s: String) { FileHandle.standardOutput.write(Data((s + "\n").utf8)) }
func pressed() {
    if isDown { return }
    isDown = true; isHeld = false
    let work = DispatchWorkItem { if isDown { isHeld = true; tell("down") } }
    holdTimer = work
    DispatchQueue.main.asyncAfter(deadline: .now() + 0.25, execute: work)
}
/// true: it was a short press
func released() -> Bool {
    guard isDown else { return false }
    isDown = false
    holdTimer?.cancel()
    if isHeld { isHeld = false; tell("up"); return false }
    return true
}
func onKey(_ proxy: CGEventTapProxy, _ kind: CGEventType, _ event: CGEvent, _ info: UnsafeMutableRawPointer?) -> Unmanaged<CGEvent>? {
    let pass = Unmanaged.passUnretained(event)
    if kind == .tapDisabledByTimeout || kind == .tapDisabledByUserInput { if let t = tap { CGEvent.tapEnable(tap: t, enable: true) }; return pass }
    if event.getIntegerValueField(.eventSourceUserData) == ours { return pass }
    let code = event.getIntegerValueField(.keyboardEventKeycode)
    if hold.bit != 0 { // a modifier: it types nothing, so it goes on to the programs
        if kind == .flagsChanged && code == hold.code { if event.flags.rawValue & hold.bit != 0 { pressed() } else { _ = released() } }
        else if kind == .keyDown && isDown && !isHeld { isDown = false; holdTimer?.cancel() } // a shortcut with this key, not a talk
        return pass
    }
    guard code == hold.code, kind == .keyDown || kind == .keyUp else { return pass }
    if kind == .keyDown { pressed() }
    else if released() {
        for down in [true, false] {
            guard let e = CGEvent(keyboardEventSource: nil, virtualKey: CGKeyCode(code), keyDown: down) else { continue }
            e.setIntegerValueField(.eventSourceUserData, value: ours)
            e.post(tap: .cghidEventTap)
        }
    }
    return nil
}
func watchKey(_ vk: Int) {
    guard let key = holdKeys[vk] else { exit(2) }
    hold = key
    DispatchQueue.global().async { while readLine() != nil {}; exit(0) }
    func open() {
        var mask: CGEventMask = 0
        for kind in [CGEventType.keyDown, .keyUp, .flagsChanged] { mask |= CGEventMask(1) << CGEventMask(kind.rawValue) }
        tap = CGEvent.tapCreate(tap: .cgSessionEventTap, place: .headInsertEventTap, options: .defaultTap, eventsOfInterest: mask, callback: onKey, userInfo: nil)
        // Without the permission there is no tap. The user may give it at any moment
        guard let t = tap else { DispatchQueue.main.asyncAfter(deadline: .now() + 5, execute: open); return }
        CFRunLoopAddSource(CFRunLoopGetMain(), CFMachPortCreateRunLoopSource(nil, t, 0), .commonModes)
        CGEvent.tapEnable(tap: t, enable: true)
        tell("ready")
    }
    open()
}
