"""Capture the Roblox Studio window only, without focusing it.
usage: wincap.py shot out.png | wincap.py rec seconds out.mp4 [ffmpeg]"""
import ctypes, sys, time, subprocess
from ctypes import wintypes as W
u, g = ctypes.windll.user32, ctypes.windll.gdi32
u.SetProcessDPIAware()
for f, r in ((u.GetDC, W.HDC), (g.CreateCompatibleDC, W.HDC), (g.CreateCompatibleBitmap, W.HBITMAP), (g.SelectObject, W.HGDIOBJ)):
    f.restype = r
u.PrintWindow.argtypes = [W.HWND, W.HDC, W.UINT]; u.GetDC.argtypes = [W.HWND]
g.CreateCompatibleDC.argtypes = [W.HDC]; g.CreateCompatibleBitmap.argtypes = [W.HDC, ctypes.c_int, ctypes.c_int]
g.SelectObject.argtypes = [W.HDC, W.HGDIOBJ]
g.GetDIBits.argtypes = [W.HDC, W.HBITMAP, W.UINT, W.UINT, ctypes.c_void_p, ctypes.c_void_p, W.UINT]

def studio():
    found = []
    @ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    def cb(h, _):
        b = ctypes.create_unicode_buffer(512); u.GetWindowTextW(h, b, 512)
        if b.value.endswith("- Roblox Studio") and u.IsWindowVisible(h): found.append(h)
        return True
    u.EnumWindows(cb, 0)
    if not found: sys.exit("Studio window not found")
    return found[0]

class Grabber:
    def __init__(self):
        self.h = studio(); r = W.RECT(); u.GetWindowRect(self.h, ctypes.byref(r))
        self.w, self.ht = (r.right - r.left) // 2 * 2, (r.bottom - r.top) // 2 * 2
        screen = u.GetDC(None); self.dc = g.CreateCompatibleDC(screen)
        self.bmp = g.CreateCompatibleBitmap(screen, self.w, self.ht); g.SelectObject(self.dc, self.bmp)
        hdr = (ctypes.c_uint32 * 10)(40, self.w, (-self.ht) & 0xFFFFFFFF, 1 | (32 << 16))
        self.hdr, self.buf = hdr, ctypes.create_string_buffer(self.w * self.ht * 4)
    def frame(self):
        ok = u.PrintWindow(self.h, self.dc, 2)
        g.GetDIBits(self.dc, self.bmp, 0, self.ht, self.buf, ctypes.byref(self.hdr), 0)
        return ok

if __name__ == "__main__":
    c = Grabber()
    if sys.argv[1] == "shot":
        from PIL import Image
        t = time.time(); ok = c.frame()
        im = Image.frombuffer("RGB", (c.w, c.ht), c.buf, "raw", "BGRX", 0, 1)
        im.save(sys.argv[2])
        print("ok", ok, c.w, c.ht, "ms", int((time.time() - t) * 1000), "extrema", im.getextrema())
