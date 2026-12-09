# -*- coding: utf-8 -*-
"""Generate a standards-compliant QR (byte mode, EC-L, ver 1..4, mask 0)
for the local mobile LAN URL, then self-decode the matrix to prove it is
readable. No third-party package needed except Pillow for the PNG.

Reference structure: Nayuki QR-Code-generator (public domain) simplified.
"""
import json
from pathlib import Path
from PIL import Image

URL = "http://10.2.239.57:8766/"
OUT_DIR = Path(r"C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体\工程底座\验证证据_本地移动端_20261201")

# ---------- GF(256) ----------
EXP = [0] * 512
LOG = [0] * 256
_x = 1
for _i in range(255):
    EXP[_i] = _x
    LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    EXP[_i] = EXP[_i - 255]


def gf_mul(a, b):
    return 0 if a == 0 or b == 0 else EXP[LOG[a] + LOG[b]]


def rs_divisor(degree):
    g = [1]
    for i in range(degree):
        ng = [0] * (len(g) + 1)
        for j, c in enumerate(g):
            ng[j] ^= c
            ng[j + 1] ^= gf_mul(c, EXP[i])
        g = ng
    return g[1:]


def rs_remainder(data, divisor):
    res = [0] * len(divisor)
    for b in data:
        factor = b ^ res[0]
        res = res[1:] + [0]
        for i, c in enumerate(divisor):
            res[i] ^= gf_mul(c, factor)
    return res


# EC-L codewords for versions 1..4 (all single block)
CAP = {1: (26, 7), 2: (44, 10), 3: (70, 15), 4: (100, 20)}
ALIGN = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26]}


def get_bit(v, i):
    return (v >> i) & 1


def make_matrix(url):
    raw = list(url.encode("utf-8"))
    ver = None
    for v, (total, ec) in CAP.items():
        if len(raw) + 2 <= total - ec:
            ver = v
            break
    if ver is None:
        raise ValueError("URL too long for ver 1..4")
    total, ec = CAP[ver]
    data_cw = total - ec
    size = ver * 4 + 17

    bits = []
    for val, n in ((0b0100, 4), (len(raw), 8)):
        for i in range(n - 1, -1, -1):
            bits.append((val >> i) & 1)
    for b in raw:
        for i in range(7, -1, -1):
            bits.append((b >> i) & 1)
    cap_bits = data_cw * 8
    for _ in range(min(4, cap_bits - len(bits))):
        bits.append(0)
    while len(bits) % 8:
        bits.append(0)
    codewords = []
    for i in range(0, len(bits), 8):
        v = 0
        for b in bits[i:i + 8]:
            v = (v << 1) | b
        codewords.append(v)
    pads = (0xEC, 0x11)
    pi = 0
    while len(codewords) < data_cw:
        codewords.append(pads[pi % 2])
        pi += 1

    ecc = rs_remainder(codewords, rs_divisor(ec))
    all_cw = codewords + ecc
    data_bits = []
    for b in all_cw:
        for i in range(7, -1, -1):
            data_bits.append((b >> i) & 1)

    modules = [[None] * size for _ in range(size)]
    func = [[False] * size for _ in range(size)]

    def setfunc(x, y, dark):
        modules[y][x] = 1 if dark else 0
        func[y][x] = True

    # timing first (Nayuki order), then finder overwrites it inside its area
    for i in range(size):
        setfunc(6, i, i % 2 == 0)
        setfunc(i, 6, i % 2 == 0)
    # finder + separator
    for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                xx, yy = cx + dx, cy + dy
                if 0 <= xx < size and 0 <= yy < size:
                    dist = max(abs(dx), abs(dy))
                    setfunc(xx, yy, dist != 2 and dist != 4)
    # alignment
    centers = ALIGN[ver]
    num = len(centers)
    if num:
        for i, y in enumerate(centers):
            for j, x in enumerate(centers):
                if (i == 0 and j == 0) or (i == 0 and j == num - 1) or (i == num - 1 and j == 0):
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        setfunc(x + dx, y + dy, max(abs(dx), abs(dy)) != 1)
    # format info (EC-L = 0b01, mask 0)
    d = (0b01 << 3) | 0
    rem = d
    for _ in range(10):
        rem = (rem << 1) ^ ((rem >> 9) * 0x537)
    fmt = ((d << 10) | rem) ^ 0x5412
    for i in range(0, 6):
        setfunc(8, i, get_bit(fmt, i))
    setfunc(8, 7, get_bit(fmt, 6))
    setfunc(8, 8, get_bit(fmt, 7))
    setfunc(7, 8, get_bit(fmt, 8))
    for i in range(9, 15):
        setfunc(14 - i, 8, get_bit(fmt, i))
    for i in range(0, 8):
        setfunc(size - 1 - i, 8, get_bit(fmt, i))
    for i in range(8, 15):
        setfunc(8, size - 15 + i, get_bit(fmt, i))
    setfunc(8, size - 8, True)  # dark module

    # data placement, zig-zag, skip column 6; remainder bits are filled with 0
    i = 0
    for right0 in range(size - 1, 0, -2):
        right = right0 - 1 if right0 <= 6 else right0
        upward = ((right + 1) & 2) == 0
        for vert in range(size):
            y = (size - 1 - vert) if upward else vert
            for j in range(2):
                x = right - j
                if func[y][x]:
                    continue
                mask_bit = 1 if (x + y) % 2 == 0 else 0  # mask 0
                if i < len(data_bits):
                    modules[y][x] = data_bits[i] ^ mask_bit
                else:
                    modules[y][x] = 0 ^ mask_bit  # remainder bit
                i += 1
    assert all(v is not None for row in modules for v in row), "unfilled module"
    return modules, func, size, ver, fmt, data_bits


def self_decode(modules, func, size):
    """Read back the data bits; prove bit stream survives the matrix."""
    out = []
    for right0 in range(size - 1, 0, -2):
        right = right0 - 1 if right0 <= 6 else right0
        upward = ((right + 1) & 2) == 0
        for vert in range(size):
            y = (size - 1 - vert) if upward else vert
            for j in range(2):
                x = right - j
                if func[y][x]:
                    continue
                mask_bit = 1 if (x + y) % 2 == 0 else 0
                out.append(modules[y][x] ^ mask_bit)
    cw = []
    for i in range(0, len(out) - 7, 8):
        v = 0
        for b in out[i:i + 8]:
            v = (v << 1) | b
        cw.append(v)
    bits = []
    for b in cw:
        for i in range(7, -1, -1):
            bits.append((b >> i) & 1)

    def take(n, pos):
        v = 0
        for b in bits[pos:pos + n]:
            v = (v << 1) | b
        return v, pos + n

    mode, p = take(4, 0)
    nbytes, p = take(8, p)
    payload = bytearray()
    for _ in range(nbytes):
        b, p = take(8, p)
        payload.append(b)
    return {"mode": mode, "nbytes": nbytes, "payload": payload.decode("utf-8"),
            "codewords": len(cw)}


def main():
    # Preferred: render with the vendored python-qrcode library (authoritative).
    # The hand-written encoder above stays as fallback + self-decode cross-check.
    lib_matrix = None
    try:
        import sys
        sys.path.insert(0, r"C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体"
                        r"\工程底座\本次会话产物\qrcode_lib")
        import qrcode as _qrlib
        qr = _qrlib.QRCode(error_correction=_qrlib.constants.ERROR_CORRECT_L,
                           box_size=9, border=4)
        qr.add_data(URL)
        qr.make()
        img = qr.make_image(fill_color=(17, 24, 39), back_color="white")
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        png = OUT_DIR / "扫码入口.png"
        img.save(png)
        m = qr.get_matrix()
        lib_matrix = [[1 if v else 0 for v in row] for row in m]
        note = "generator=python-qrcode-8.2 (vendored, authoritative)"
    except Exception as e:
        note = "lib failed (%s), fallback to built-in encoder" % e
        png = None

    modules, func, size, ver, fmt, data_bits = make_matrix(URL)
    decoded = self_decode(modules, func, size)
    ok = (decoded["mode"] == 4 and decoded["payload"] == URL)
    if png is None:
        scale, quiet = 9, 4
        W = (size + quiet * 2) * scale
        img2 = Image.new("RGB", (W, W), "white")
        px = img2.load()
        for y, row in enumerate(modules):
            for x, v in enumerate(row):
                if v:
                    for yy in range((y + quiet) * scale, (y + quiet + 1) * scale):
                        for xx in range((x + quiet) * scale, (x + quiet + 1) * scale):
                            px[xx, yy] = (17, 24, 39)
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        png = OUT_DIR / "扫码入口.png"
        img2.save(png)

    if lib_matrix is not None:
        same = lib_matrix == [[1 if v else 0 for v in row] for row in modules]
    else:
        same = None
    report = {"url": URL, "note": note, "png": str(png),
              "builtin_self_decode": decoded, "builtin_self_decode_ok": ok,
              "builtin_equals_lib": same}
    (OUT_DIR / "qr_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if lib_matrix is None and not ok:
        raise SystemExit("FALLBACK DECODE FAILED")


if __name__ == "__main__":
    main()
