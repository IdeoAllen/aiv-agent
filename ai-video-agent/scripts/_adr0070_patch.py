"""ADR-0070 mobile adaptation patch (byte-level, ASCII-only source).

Only CSS media queries + data-label attributes are added. DOM structure,
wording, routes, contracts and desktop rendering stay unchanged.
Every replacement asserts a unique anchor to avoid duplicated blocks.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "webapp"
N = 0


def u(s):
    """Chinese label -> utf-8 data-label attribute bytes (source stays ASCII)."""
    return ('data-label="%s"' % s).encode("utf-8")


def sub(p, old, new, tag):
    global N
    b = p.read_bytes()
    c = b.count(old)
    if c != 1:
        print("ANCHOR FAIL %s count=%d" % (tag, c))
        sys.exit(2)
    p.write_bytes(b.replace(old, new, 1))
    N += 1
    print("  ok", tag)


def nl_of(p):
    b = p.read_bytes()
    return b"\r\n" if b.count(b"\r\n") > b.count(b"\n") // 2 else b"\n"


# 1) viewport-fit=cover for iPhone notch / home indicator
p = ROOT / "index.html"
sub(p,
    b'<meta name="viewport" content="width=device-width, initial-scale=1.0" />',
    b'<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />',
    "index.html viewport-fit")

# 2) safe-area padding on the phone shell
p = ROOT / "src/pages/WorkbenchLayout.vue"
sub(p,
    b'.wb{padding:5px}',
    b'.wb{padding:5px 5px max(5px, env(safe-area-inset-bottom))}',
    "WorkbenchLayout safe-area")

# 3) global run-log table -> stacked cards on phones (theme.css)
p = ROOT / "src/styles/theme.css"
b = p.read_bytes()
nl = nl_of(p)
add = nl.join([
    b'',
    b'/* ADR-0070: run-log table becomes stacked cards on narrow screens.',
    b'   Desktop (>=721px) keeps the original 4.0 table byte-for-byte. */',
    b'@media (max-width:720px){',
    b'  table.list,table.list tbody,table.list tr,table.list td{display:block;width:100%;box-sizing:border-box}',
    b'  table.list thead{display:none}',
    b'  table.list tr{border:1px solid var(--rule);border-radius:var(--radius2);background:var(--sheet);padding:8px 12px;margin-bottom:10px}',
    b'  table.list td{border:0;padding:5px 0;display:flex;align-items:baseline;gap:10px;min-height:21px;font-size:12.5px}',
    b'  table.list td::before{content:attr(data-label);flex:0 0 64px;color:var(--ink3);font-size:11.5px}',
    b'  table.list td:not([data-label])::before,table.list td[colspan]::before{display:none}',
    b'  table.list td.muted{color:var(--ink3)}',
    b'  table.list td.row{justify-content:flex-end;border-top:1px solid var(--rule);padding-top:8px;margin-top:4px}',
    b'}',
    b'',
])
if b'ADR-0070' in b:
    print("theme.css already patched, skip")
else:
    p.write_bytes(b.rstrip(b"\r\n") + nl + add + nl)
    N += 1
    print("  ok theme.css mobile table")

# 4) data-label on run-log cells (labels are the original 4.0 header words)
p = ROOT / "src/pages/HistoryPage.vue"
REPL = [
    (b'<td class="muted">{{ (j.created_at', u('\u65f6\u95f4')),          # time
    (b'<td>{{ j.project_id?.slice(0, 8) }}</td>', u('\u9879\u76ee')),    # project
    (b'<td>{{ STAGE_ZH[j.stage] ?? j.stage }}</td>', u('\u9636\u6bb5')),  # stage
    (b'<td class="muted">{{ j.profile_source }}', u('\u6765\u6e90')),     # source
    (b'<td class="muted">{{ j.elapsed_ms ', u('\u8017\u65f6')),           # elapsed
    (b'<td>{{ STAGE_ZH[st.stage] }}</td>', u('\u9636\u6bb5')),            # detail stage
    (b'<td>{{ ZH_STATE[st.state] ?? st.state }}</td>', u('\u72b6\u6001')),  # detail state
    (b'<td>{{ st.cache_hit ? ', u('\u7f13\u5b58')),                     # detail cache
    (b'<td class="muted">{{ st.error_code }}', u('\u9519\u8bef')),       # detail error
]
for i, (old, lbl) in enumerate(REPL):
    # insert attribute right after the opening <td ...> tag prefix
    if old.endswith(b'</td>'):
        new = old.replace(b'<td>', b'<td ' + lbl + b'>', 1)
    else:
        # anchor ends mid-expression: find the first '>' of the opening tag
        head = old.split(b'>', 1)[0]
        rest = old[len(head):]          # already starts with the '>' of the tag
        new = head + b' ' + lbl + rest
    sub(p, old, new, "HistoryPage td #%d" % (i + 1))

# 5) voice select gets its own row on phones (was squeezed to ~88px)
p = ROOT / "src/steps/Step3Voice.vue"
sub(p,
    b'<select v-model="f.voiceId" class="u-inp" style="flex:1">',
    b'<select v-model="f.voiceId" class="u-inp voice-select" style="flex:1">',
    "Step3Voice voice-select class")

p = ROOT / "src/styles/steps.css"
b = p.read_bytes()
nl = nl_of(p)
add = nl.join([
    b'',
    b'/* ADR-0070: narrow screens give the voice dropdown a full row. */',
    b'@media (max-width:720px){select.voice-select{min-width:100%}}',
    b'',
])
if b'voice-select' in b:
    print("steps.css already patched, skip")
else:
    p.write_bytes(b.rstrip(b"\r\n") + nl + add + nl)
    N += 1
    print("  ok steps.css voice-select")

print("PATCHED", N)
