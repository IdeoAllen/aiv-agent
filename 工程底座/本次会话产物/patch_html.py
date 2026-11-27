import shutil

SRC = r"C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体\爆款素材播放器.html"
DST = r"C:\Users\43594\WorkBuddy\spaces\2026_11_26_13-20-38\electron-app\index.html"
s = open(SRC, encoding="utf-8").read()
n = 0

def rep(old, new, label):
    global s, n
    c = s.count(old)
    assert c == 1, f"{label}: expected 1 occurrence, got {c}"
    s = s.replace(old, new, 1)
    n += 1
    print("OK", label)

CSS = """
/* ---------- 纯音频态 / 无封面占位 ---------- */
.audio-cover{
  position:absolute;inset:0;z-index:2;display:none;place-items:center;text-align:center;
  background:radial-gradient(circle at 50% 42%,#23252b 0%,#141519 58%,var(--stage) 100%);
}
.stage.audio-mode .audio-cover{display:grid}
.stage.audio-mode video{opacity:0}
.stage.audio-mode .stage-info,.stage.audio-mode .bigplay{display:none}
.ac-inner{display:grid;justify-items:center;gap:16px;padding:24px;max-width:100%}
.ac-disc{
  width:148px;height:148px;border-radius:50%;display:grid;place-items:center;color:var(--gold);
  background:linear-gradient(145deg,#2c2e35,#191a1f);
  border:1px solid #ffffff18;box-shadow:0 18px 50px #0009,inset 0 0 0 8px #ffffff08;
}
.ac-disc svg{width:54px;height:54px;fill:none;stroke:currentColor;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round}
.ac-tag{font-size:11px;letter-spacing:.14em;color:var(--gold);border:1px solid #d4af6944;border-radius:20px;padding:4px 12px}
.ac-title{font-size:20px;font-weight:700;color:#f2f2f4;max-width:78%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ac-sub{font-size:13px;color:#8b8d96;max-width:78%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
</style>"""
rep("</style>", CSS, "audio CSS")

AUDIO_HTML = """      <video id="v" preload="metadata" playsinline></video>
      <div class="audio-cover">
        <div class="ac-inner">
          <div class="ac-disc"><svg viewBox="0 0 24 24"><path d="M9 18V5l10-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="16" cy="16" r="3"/></svg></div>
          <div class="ac-tag">AUDIO · 音频播放</div>
          <div class="ac-title" id="acTitle">音频文件</div>
          <div class="ac-sub" id="acSub">拖入 mp3 / m4a 即可播放</div>
        </div>
      </div>"""
rep('      <video id="v" preload="metadata" playsinline></video>', AUDIO_HTML, "audio overlay HTML")

rep("""  return [h,m,x].map(n=>String(n).padStart(2,'0')).join(':');
}
let toastTimer;""",
    """  return [h,m,x].map(n=>String(n).padStart(2,'0')).join(':');
}
function fmtShort(s){
  if(!isFinite(s)||s<0)s=0;
  return Math.floor(s/60)+':'+String(Math.floor(s%60)).padStart(2,'0');
}
let toastTimer;""", "fmtShort")

rep("""  v.src=encodeURI(it.src);
  $('filename').textContent=it.src;""",
    """  v.src=encodeURI(it.src);
  if(it.cover) v.poster=encodeURI(it.cover); else v.removeAttribute('poster');
  $('filename').textContent=it.name||it.src;
  $('stage').classList.remove('audio-mode');""", "poster + filename")

rep("v.addEventListener('loadedmetadata',()=>{ $('dur').textContent=fmt(v.duration); });",
    """v.addEventListener('loadedmetadata',()=>{
  $('dur').textContent=fmt(v.duration);
  const audio=!v.videoWidth;
  $('stage').classList.toggle('audio-mode',audio);
  if(audio){
    $('acTitle').textContent=list[idx].title;
    $('acSub').textContent=list[idx].sub||'音频文件';
  }
  const d=fmtShort(v.duration);
  if(list[idx] && list[idx].dur!==d){ list[idx].dur=d; renderList(); }
});""", "loadedmetadata audio mode")

rep("""    list.push({title:f.name.replace(/\\.[^.]+$/,''),sub:'本地拖入 · '+(f.size/1048576).toFixed(1)+' MB',
      src:url,cover:'',dur:'--:--',star:false,url:url});""",
    """    list.push({title:f.name.replace(/\\.[^.]+$/,''),sub:'本地拖入 · '+(f.size/1048576).toFixed(1)+' MB',
      name:f.name,src:url,cover:'',dur:'--:--',star:false,url:url});""", "addFiles name")

rep("if(!v.src) return say('先添加一个视频');", "if(!v.src) return say('先添加一个音视频文件');", "toggle hint")
rep("say('浏览器阻止了自动播放，点一下播放按钮')", "say('自动播放被拦截，点一下播放按钮')", "autoplay hint")
rep("say('视频无法加载：请双击本 HTML 用 Chrome 打开，或拖入文件')", "say('文件无法加载：请检查编码格式，或拖入其他文件')", "error hint")

open(SRC, "w", encoding="utf-8").write(s)
shutil.copyfile(SRC, DST)
print(f"TOTAL {n} edits; bytes={len(s.encode('utf-8'))}; synced to electron-app/index.html")
