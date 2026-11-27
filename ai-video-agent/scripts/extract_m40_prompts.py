"""开发期只读提取工具：从兼容引擎可执行文件（PyInstaller）中抽取提示词/规则字符串。

背景：其前端 /config/prompt/ 只暴露 prompt1(改写) / prompt2(人设)，
其余应用提示词硬编码在后端 PYZ 字节码里。本脚本解析 CArchive -> PYZ ->
各模块 .pyc 数据，抽取中文常量串，输出清单供「是否有用 / 是否复用」评价。

可执行文件路径只由 AIV_REFERENCE_EXE 显式指定，不内置任何第三方安装路径
（ADR-0019）。只读：不修改源目录、不执行其代码、不联网。
用法：AIV_REFERENCE_EXE=<path> python scripts/extract_m40_prompts.py
"""
import json
import os
import pathlib
import re
import struct
import sys
import zlib

EXE = pathlib.Path(os.environ.get("AIV_REFERENCE_EXE", ""))
OUT = pathlib.Path("_reference/m40_pyz_strings.json")
MAGIC = b"MEI\x0c\x0b\x0a\x0b\x0e"

# 提示词特征词：用于筛选真正有价值的字符串
KEYS = (
    "黄金三秒", "违禁词", "人设", "口播", "文案", "改写", "仿写", "标题",
    "话题", "封面", "prompt", "系统提示", "角色", "技能", "限制", "任务",
    "输出", "重复度", "降重", "敏感词", "抖音", "爆款", "字幕", "标签",
)


def parse_carchive(data: bytes):
    pos = data.rfind(MAGIC)
    if pos < 0:
        raise RuntimeError("未找到 PyInstaller CArchive cookie")
    magic, pkg_len, toc_off, toc_len, pyvers, pylib = struct.unpack(
        "!8sIIII64s", data[pos:pos + 88])
    base = pos + 88 - pkg_len
    toc = data[base + toc_off: base + toc_off + toc_len]
    entries, p = [], 0
    while p + 18 <= len(toc):
        (elen,) = struct.unpack("!I", toc[p:p + 4])
        if elen < 18 or p + elen > len(toc):
            break
        off, clen, ulen, flag, typ = struct.unpack("!IIIBc", toc[p + 4:p + 18])
        name = toc[p + 18:p + elen].rstrip(b"\0").decode("utf-8", "replace")
        entries.append({"name": name, "off": off, "clen": clen,
                        "ulen": ulen, "flag": flag, "typ": typ.decode("ascii", "replace")})
        p += elen
    return base, pyvers, entries


def pyz_modules(raw: bytes):
    """返回 [(module_name, decompressed_pyc_bytes)]。

    注意：参考实现后端是 CPython 3.11，本机是 3.13，marshal 对 code object
    格式不兼容；但 PYZ TOC 只是 dict/tuple/int/str，通常可跨版本解析。
    若 TOC 解析失败，回退为「按 zlib 签名定位 + memoryview 零拷贝解压」，
    避免逐字节切片 99MB 造成 O(n^2) 卡死。
    """
    if raw[:4] != b"PYZ\0":
        return None
    (toc_off,) = struct.unpack("!I", raw[8:12])
    print("  PYZ header ok, toc_off=%d, raw=%.1fMB" %
          (toc_off, len(raw) / 1024 / 1024), flush=True)
    try:
        import marshal
        toc = marshal.loads(raw[toc_off:])
        # PyInstaller 新版 PYZ TOC 是 list[(name, (typecode, off, len))]
        if isinstance(toc, (list, tuple)):
            toc = dict(toc)
        if isinstance(toc, dict):
            out = []
            for name, meta in toc.items():
                try:
                    _typ, off, length = meta
                    blob = raw[off:off + length]
                    d = zlib.decompress(blob) if blob[:1] == b"x" else blob
                    out.append((name, d))
                except Exception:
                    continue
            if out:
                print("  PYZ TOC 解析成功: %d 模块" % len(out), flush=True)
                return out
            print("  [warn] PYZ TOC 为空", flush=True)
        else:
            print("  [warn] PYZ TOC 类型:", type(toc).__name__, flush=True)
    except Exception as e:
        print("  [warn] PYZ TOC marshal 解析失败: %r" % (e,), flush=True)

    # 回退：按 zlib 签名快速定位（memoryview 零拷贝）
    import time
    t0 = time.time()
    mv = memoryview(raw)
    found, seen = [], set()
    for sig in (b"\x78\x9c", b"\x78\xda", b"\x78\x01", b"\x78\x5e"):
        start = 0
        while True:
            i = raw.find(sig, start)
            if i < 0:
                break
            start = i + 2
            if i in seen:
                continue
            if time.time() - t0 > 90:
                print("  [warn] 回退扫描超时，提前结束", flush=True)
                return found
            try:
                d = zlib.decompressobj().decompress(mv[i:])
                if len(d) > 64:
                    seen.add(i)
                    found.append((f"zlib@{i}", d))
            except Exception:
                pass
    print("  回退扫描得到 %d 段 (%.1fs)" % (len(found), time.time() - t0), flush=True)
    return found


def chinese_strings(blob: bytes, min_len: int = 12):
    """从 .pyc 数据里抽中英混排的可读常量串。"""
    pat = re.compile(rb"(?:[\xe0-\xef][\x80-\xbf]{2}|[\x20-\x7e]){%d,}" % min_len)
    seen, out = set(), []
    for m in pat.finditer(blob):
        try:
            s = m.group().decode("utf-8", "replace").strip()
        except Exception:
            continue
        # 至少含 4 个汉字，避免纯 ASCII 噪音
        if sum(1 for c in s if "\u4e00" <= c <= "\u9fa5") < 4:
            continue
        if s in seen:
            continue
        seen.add(s)
        out.append(s)
    return out


def main():
    if not EXE.is_file():
        print("参考实现后端不存在:", EXE)
        return 1
    data = EXE.read_bytes()
    print("exe size = %.1f MB" % (len(data) / 1024 / 1024))
    base, pyvers, entries = parse_carchive(data)
    print("CArchive: python=%s entries=%d" % (pyvers, len(entries)))
    pyz = [e for e in entries if e["name"].startswith("PYZ")]
    print("PYZ entries:", [(e["name"], e["clen"]) for e in pyz])

    mods = []
    for e in pyz:
        blob = data[base + e["off"]: base + e["off"] + e["clen"]]
        if e["flag"]:
            blob = zlib.decompress(blob)
        mods.extend(pyz_modules(blob) or [])
    print("模块数 =", len(mods))

    # 全量保留每个模块的中文常量串（便于后续按模块名检索，不丢信息）
    all_hits = {}
    for name, blob in mods:
        strs = chinese_strings(blob)
        if strs:
            all_hits[name] = strs
    total = sum(len(v) for v in all_hits.values())
    print("含中文模块 =", len(all_hits), " 字符串 =", total, flush=True)

    # 疑似提示词/规则：含特征词或长串
    cands = [(m, s) for m, ss in all_hits.items() for s in ss
             if any(k in s for k in KEYS) or len(s) > 120]
    cands.sort(key=lambda x: -len(x[1]))
    print("\n=== 最长 20 条（疑似完整提示词/规则） ===")
    for m, s in cands[:20]:
        print("[%s] %d字 :: %s" % (m[:52], len(s), s[:170].replace("\n", " ")))

    # 按模块名定位：与文案/标题/封面/合规相关的应用模块
    MOD_KWS = ("rewrite", "title", "cover", "legal", "prompt", "word",
               "text", "bailian", "topic", "douyin", "audit", "sensitive")
    focus = {m: ss for m, ss in all_hits.items()
             if any(k in m.lower() for k in MOD_KWS)}
    print("\n=== 相关应用模块 %d 个 ===" % len(focus))
    for m in sorted(focus)[:40]:
        ss = focus[m]
        print("  %s (%d 串): %s" % (m, len(ss),
              " | ".join(x[:60] for x in ss[:4])))

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"exe": str(EXE), "modules": len(mods),
                               "focus_modules": focus, "all_hits": all_hits},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n已落盘 ->", OUT, OUT.stat().st_size, "bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
