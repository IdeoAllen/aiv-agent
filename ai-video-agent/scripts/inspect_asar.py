"""只读解包参考软件 app.asar，输出文件清单、功能中文词条、素材清单。

不修改 C:\\上游参考实现 下任何文件；产物写入本项目 _reference/。
asar 头部为 Chromium Pickle 变体，自动探测 JSON 起点并用文件魔数校验数据区偏移。
"""
import json
import os
import re
import struct
import collections

ASAR = r"上游参考实现目录\resources\app.asar"
ROOT = r"D:\AI\craft-anything\projects\ai-video-agent\_reference"
OUT = os.path.join(ROOT, "asar_extracted")
os.makedirs(OUT, exist_ok=True)

with open(ASAR, "rb") as f:
    blob = f.read(300000)

start = blob.find(b'{"files"')
if start < 0:
    start = blob.find(b"{")
hdr, end = json.JSONDecoder().raw_decode(blob[start:].decode("utf-8", errors="strict"))
json_end = start + end
print("json start:", start, "json end:", json_end, "first bytes:", blob[:20])

files = []


def walk(node, prefix=""):
    for k, v in node.get("files", {}).items():
        p = prefix + "/" + k
        if "files" in v:
            walk(v, p)
        else:
            files.append((p, int(v.get("size", 0)), int(v.get("offset", 0))))


walk(hdr)

MAGIC = {
    ".png": b"\x89PNG", ".jpg": b"\xff\xd8", ".jpeg": b"\xff\xd8",
    ".gif": b"GIF8", ".webp": b"RIFF", ".ico": b"\x00\x00\x01\x00",
    ".json": b"{", ".html": b"<", ".js": b"", ".css": b"", ".svg": b"<",
    ".mp3": b"ID3", ".wav": b"RIFF", ".ttf": b"\x00\x01\x00\x00",
    ".otf": b"OTTO",
}

# 候选数据区起点：JSON 结束后的 4 字节对齐位置 ± 若干
candidates = []
for delta in range(0, 24):
    candidates.append(json_end + delta)


def score(ds):
    ok = 0
    with open(ASAR, "rb") as f:
        for p, size, off in files:
            if size <= 0:
                continue
            ext = os.path.splitext(p)[1].lower()
            m = MAGIC.get(ext)
            if not m:
                continue
            f.seek(ds + off)
            got = f.read(len(m))
            if got == m:
                ok += 1
    return ok


best = max(candidates, key=score)
data_start = best
print("data_start:", data_start, "magic_hits:", score(data_start))

with open(ASAR, "rb") as f:
    for p, size, off in files:
        rel = p.lstrip("/")
        dst = os.path.join(OUT, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        f.seek(data_start + off)
        with open(dst, "wb") as g:
            g.write(f.read(size))

with open(os.path.join(ROOT, "asar_files.txt"), "w", encoding="utf-8") as g:
    for p, size, off in files:
        g.write(f"{size}\t{p}\n")

# 抽取全部中文词条（功能名 / 按钮 / 提示 / 配置项）
zh = collections.Counter()
for base, _, names in os.walk(OUT):
    for n in names:
        if not n.lower().endswith((".js", ".html", ".json", ".css", ".ts", ".md", ".txt")):
            continue
        fp = os.path.join(base, n)
        try:
            text = open(fp, "r", encoding="utf-8", errors="ignore").read()
        except OSError:
            continue
        for m in re.findall(r"[\u4e00-\u9fff][\u4e00-\u9fff0-9A-Za-z·\-—_/（）()【】\[\]：:，,。.!！?？ ]{1,40}", text):
            zh[m.strip()] += 1

with open(os.path.join(ROOT, "asar_zh_terms.txt"), "w", encoding="utf-8") as g:
    for term, c in zh.most_common():
        g.write(f"{c}\t{term}\n")

print("files:", len(files), "total_size:", sum(s for _, s, _ in files))
print("zh_terms:", len(zh))
print("=== top-level ===")
for k in hdr.get("files", {}):
    print(" ", k)
print("=== largest 30 files ===")
for p, s, o in sorted(files, key=lambda x: -x[1])[:30]:
    print(f"  {s:>10} {p}")
print("=== zh top 150 ===")
for term, c in zh.most_common(150):
    print(f"  {c:>5} {term}")
