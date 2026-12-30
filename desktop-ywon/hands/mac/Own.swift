// macOS gives the microphone, the screen and the keys to the program that has started a process, not to the process itself.
// The character may be started by the launcher, which leaves at once, or by the bridge inside of Claude or Codex: the
// permission would then be asked in their name. A process started through here answers for itself (as Qt Creator and Chrome do).
import Darwin

func own(_ command: [String]) -> Never {
    var attributes: posix_spawnattr_t?
    posix_spawnattr_init(&attributes)
    posix_spawnattr_setflags(&attributes, Int16(POSIX_SPAWN_SETEXEC)) // the same process goes on as the other program
    typealias Disclaim = @convention(c) (UnsafeMutablePointer<posix_spawnattr_t?>, Int32) -> Int32
    // Not in the public headers. Without it the program starts all the same
    if let found = dlsym(UnsafeMutableRawPointer(bitPattern: -2), "responsibility_spawnattrs_setdisclaim") {
        _ = unsafeBitCast(found, to: Disclaim.self)(&attributes, 1)
    }
    var arguments: [UnsafeMutablePointer<CChar>?] = command.map { strdup($0) }
    arguments.append(nil)
    let error = posix_spawn(nil, command[0], nil, &attributes, arguments, environ)
    fputs("\(command[0]): \(String(cString: strerror(error)))\n", stderr)
    exit(1)
}
