"""ADR-0069: make the real percent visible INSIDE the global mask.

The in-card progress bar is hidden behind the full-screen loading mask, so the
user only sees 4 animated bars. 4.0's generation-progress-dialog shows
"当前进度 N%" with a determinate progressbar from 0; do the same in the mask.
"""
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "webapp" / "src"


def patch(rel, pairs):
    p = SRC / rel
    b = p.read_bytes()
    for old, new in pairs:
        o, n = old.encode("utf-8"), new.encode("utf-8")
        if b.count(o) != 1:
            raise SystemExit(f"[FAIL] {rel}: anchor count={b.count(o)} :: {old[:70]!r}")
        b = b.replace(o, n, 1)
    p.write_bytes(b)
    print("[OK]", rel, len(b))


patch("stores/loading.ts", [
    ("    percent: 0,   // ADR-0069: real percent from jobs, 0 = indeterminate\n    closable: true,",
     "    percent: 0,   // ADR-0069: real percent from jobs, 0 = indeterminate\n"
     "    progressMode: false,  // long task -> show 4.0 determinate progressbar\n"
     "    closable: true,"),
    ("      this.cancelling = false;\n      this.percent = 0;\n      this.message = opt.message ?? '加载中...';",
     "      this.cancelling = false;\n      this.percent = 0;\n      this.progressMode = false;\n"
     "      this.message = opt.message ?? '加载中...';"),
    ("      this.cancelling = false;\n      this.closable = true;\n      this.percent = 0;\n      this.isShow = false;",
     "      this.cancelling = false;\n      this.closable = true;\n      this.percent = 0;\n"
     "      this.progressMode = false;\n      this.isShow = false;"),
])

patch("stores/flow.ts", [
    ("              L.setLoadingMessage(`${baseMsg} · ${cur}%`);\n              L.setPercent(cur);   // 4.0 generation-progress-dialog: real percent",
     "              L.setLoadingMessage(baseMsg);\n              L.setPercent(cur);   // 4.0 generation-progress-dialog: real percent"),
    ("      L.open({ message: label || LOADING_MSG[stage] || '处理中' });\n      try {",
     "      L.open({ message: label || LOADING_MSG[stage] || '处理中' });\n"
     "      L.progressMode = true;   // ADR-0069: real percent must be visible in the mask\n"
     "      try {"),
])

patch("components/LoadingMask.vue", [
    ('''        <div class="lm-bar" :class="{ det: L.percent > 0 }" role="progressbar"
             :aria-valuenow="L.percent" aria-valuemin="0" aria-valuemax="100">
          <i v-if="L.percent > 0" :style="{ width: L.percent + '%' }" />
          <i v-else />
        </div>
        <div v-if="L.percent > 0" class="lm-pct">当前进度 {{ L.percent }}%</div>''',
     '''        <div class="lm-bar" :class="{ det: L.progressMode }" role="progressbar"
             :aria-valuenow="L.percent" aria-valuemin="0" aria-valuemax="100">
          <i v-if="L.progressMode" :style="{ width: L.percent + '%' }" />
          <i v-else />
        </div>
        <div v-if="L.progressMode" class="lm-pct">当前进度 {{ L.percent }}%</div>'''),
])

print("ALL PROGRESS PATCHES OK")
