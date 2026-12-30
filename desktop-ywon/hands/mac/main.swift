// ywon-hands                  the hands of the character (Hands.swift)
// ywon-hands --keys N         push-to-talk with the key N (Keys.swift)
// ywon-hands --own PROGRAM …  becomes PROGRAM, and macOS counts it as a program of its own (Own.swift)
import AppKit

let words = CommandLine.arguments
if words.count > 2, words[1] == "--own" { own(Array(words.dropFirst(2))) }
if words.count > 2, words[1] == "--keys", let vk = Int(words[2]) { watchKey(vk) } else { Thread { serve() }.start() }
// Which program is in front and which are open is told to a process only while its main loop runs
RunLoop.main.run()
