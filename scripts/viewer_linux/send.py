"""Runs under Wine next to the game. Reads commands on stdin: "toggle", "mouse" (game sees the pointer mid-window) or a line of Lua; posts them to the game window."""
import sys, ctypes, pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "tools"))
import aoe4input as ai

for cmd in sys.stdin.buffer.read().decode("utf-8").splitlines():
    found = []

    def cb(h, _):
        n = ai.user32.GetWindowTextLengthW(h)
        if n and ai.user32.IsWindowVisible(h):
            b = ctypes.create_unicode_buffer(n + 1)
            ai.user32.GetWindowTextW(h, b, n + 1)
            if b.value.startswith("Age of Empires IV"):
                found.append(h)
        return True

    ai.user32.EnumWindows(ai._EnumProc(cb), 0)
    if not found:
        sys.exit("game window not found")
    if cmd == "toggle":
        ai.post_console_toggle(found[0], True)
    elif cmd == "mouse":
        r = (ctypes.c_long * 4)()
        ai.user32.GetClientRect(ctypes.c_void_p(found[0]), r)
        ctypes.windll.user32.PostMessageW(
            ctypes.c_void_p(found[0]),
            0x0200,
            ctypes.c_size_t(0),
            ctypes.c_ssize_t((r[3] // 2) << 16 | r[2] // 2),
        )
    else:
        ai.post_key(found[0], ai.VK_BACK, ai.SC_BACK, count=40)
        ai.post_text(found[0], cmd)
        ai.post_key(found[0], ai.VK_RETURN, ai.SC_RETURN)
