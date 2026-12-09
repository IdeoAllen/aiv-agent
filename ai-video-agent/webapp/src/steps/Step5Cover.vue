<script setup lang="ts">
/** ⑤ 设置封面 · 封面制作（ADR-0053 逐帧重排；ADR-0060 按 4.0 coverMake 收敛）
 *  4.0 coverMake：模板卡片 .cover-template-card.is-active、点击走 applyTemplate()
 *  立即应用、预览区标题「实时预览」。主画布只留模板 + 两行标题 + 底图来源
 *  + 生成 + 实时预览。
 *  ADR-0096（成哥拍板「设置封面功能简单点、配方要与实际生产效果一致」）：
 *  - 删除「文字样式·背景设置」大弹窗整块：字幕动效/阴影/边距等与封面
 *    无关、且因插件版式命中而出图几乎无效，是「配方≠产出」的根源；
 *  - 底图来源简化为「视频首帧（默认）/ 自定义图片」；运行时底图取
 *    口播原片（avatar，无烧录字幕）第一帧，插件 bgMode=frame；
 *  - 预览与出图同源：叠字颜色/描边/阴影/字号/逐行 y 全读插件 layout
 *    （此前预览读共用 f.style、出图读插件 layout，两套配方）；
 *    genCover 不再提交 f.style 覆盖插件字色（见 flow.ts）；
 *  - 成品 URL 加版本号：重出封面后不再显示浏览器缓存的旧图。
 *  ADR-0083/0091：预览画布 9:16、字号 fs×260/1080、y 绝对 px×BASE_SCALE。 */
import { computed, onMounted, ref, watch } from 'vue';
import { useFlow } from '../stores/flow';
import { useMedia } from '../stores/media';
import { get } from '../api/http';

const f = useFlow();
const m = useMedia();
const bgInput = ref<HTMLInputElement | null>(null);

/** ADR-0093：封面模板卡来自插件契约（含版式/预览/样张），数量随目录增减。 */
const coverPlugins = computed(() => m.coverPlugins);
const gridCols = computed(() => Math.min(Math.max(coverPlugins.value.length, 1), 4));
/** 预览/出图同源的唯一版式来源：插件 layout（color/stroke/strokeColor/
 *  shadow/size/y/x/split）。cover_worker 命中契约时用同一份 layout 出图。 */
const coverLayout = computed<any>(() => m.layoutOf(f.titleKind) || {});

/** 4.0「实时预览」始终按当前 drawTextSettings 叠加文字；
 *  任何编辑把预览切回编辑态，再点「生成封面」才更新成品。 */
function markDirty() {
  f.cover.generated = false;
  f.persist();
}
/** 4.0 applyTemplate(e)：选中模板即应用版式到「实时预览」。 */
function applyTemplate(t: any) {
  f.cover.template = t.cardUrl || t.url || '';
  f.titleKind = t.titleKind || f.titleKind;
  markDirty();
}
/** 底图来源：视频首帧（默认，取口播原片无字幕第一帧）/ 自定义图片。 */
function setBg(k: '形象封面' | '自定义') { f.cover.bgSource = k; markDirty(); }
async function uploadBg(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0];
  if (!file) return;
  if (!/\.(jpg|jpeg|png)$/i.test(file.name)) { f.say('仅支持 JPG / PNG 格式的图片'); return; }
  if (file.size > 5 * 1024 * 1024) { f.say('图片大小不能超过 5MB'); return; }
  const it = await m.importFile(file);
  f.cover.customBg = it.url; f.cover.bgSource = '自定义';
  markDirty(); f.say('自定义背景已选择');
}

/** ADR-0096：预览底图与出图同源——后端 cover 取 avatar 产物首帧
 *  （editor.py 已把 cover_video 翻转为 video or editor.mp4）。
 *  avatar 阶段的真实产物 URL 在 jobs.result_json.payload.video_url，
 *  只读取得，零新增接口/字段。没有 avatar 产物时逐层回落。 */
const avatarVideoUrl = ref('');
async function refreshAvatarVideo() {
  if (!f.pid) return;
  try {
    const r = await get<any>(`/api/jobs?project_id=${encodeURIComponent(f.pid)}&limit=50`);
    const j = (r.items || []).find((x: any) => x.stage === 'avatar' && x.state === 'succeeded');
    if (!j) return;
    const d = typeof j.result_json === 'string'
      ? JSON.parse(j.result_json || '{}') : (j.result_json || {});
    avatarVideoUrl.value = String(d?.payload?.video_url || d?.payload?.urls?.mp4 || '');
  } catch { /* 回落既有链，不吞错也不白屏 */ }
}
onMounted(() => void refreshAvatarVideo());
watch(() => [f.pid, f.videoUrl], () => void refreshAvatarVideo());

const previewIsProduct = computed(() => !!f.cover.url && f.cover.generated);
const previewCustom = computed(() => f.cover.bgSource === '自定义' && !!f.cover.customBg);
const previewVideoSrc = computed(() => avatarVideoUrl.value || f.clip.videoUrl || f.videoUrl || '');
/** 成品 URL 加版本号：重出封面后浏览器不再拿同 URL 的旧缓存图。 */
const productUrl = computed(() => {
  const u = String(f.cover.url || '');
  if (!u) return '';
  return u + (u.includes('?') ? '&' : '?') + 'v=' + (f.cover.rev || 0);
});
/** ADR-0076：`<video>` 用 #t=0.1 显示第一帧（与 Step3 形象缩略图同源做法）。 */
function onFirstFrame(e: Event) {
  const v = e.target as HTMLVideoElement;
  try { if (v.readyState >= 1 && v.currentTime < 0.05) v.currentTime = 0.1; } catch { /* 忽略 */ }
}

const coverLine1 = computed(() => String(f.cover.title1 || f.titles[0] || '封面标题').trim());
const coverLine2 = computed(() => String(f.cover.title2 || f.titles[1] || '').trim());
/** 4.0 coverMake 原文：ee()=ASCII 权重 2 / 其它 5，$ = 50 权重上限；
 *  X() 单行按权重截断，Ne() 按权重拆成两行。逐字复刻，不新造规则。 */
function _cw(ch: string) { const c = ch.codePointAt(0) || 0; return c <= 127 ? 2 : 5; }
function _limit(s: string, cap = 50) {
  let w = 0, out = '';
  for (const ch of Array.from(String(s || ''))) {
    const c = _cw(ch);
    if (w + c > cap) break;
    out += ch; w += c;
  }
  return out;
}
function _splitTwo(s: string): string[] {
  const lines = ['', ''];
  let i = 0, w = 0;
  for (const ch of Array.from(String(s || ''))) {
    const c = _cw(ch);
    if (w + c > 50) { i += 1; w = 0; if (i >= lines.length) break; }
    lines[i] += ch; w += c;
  }
  return lines.filter(Boolean);
}
/** ADR-0093：预览字数规则读插件 layout.split，与 cover_worker 出图同口径。 */
const previewLines = computed((): string[] => {
  const l1 = _limit(coverLine1.value);
  const l2 = _limit(coverLine2.value);
  const lay = coverLayout.value;
  const split = String(lay.split || (lay.lines === 1 ? 'single2' : 'twoLine'));
  if (split === 'single2') return [l1.slice(0, 2)];
  if (split === 'four2x2') {
    if (l2) return [l1.slice(0, 2), l2.slice(0, 2)].filter(Boolean);
    const s = l1.slice(0, 4);
    return [s.slice(0, 2), s.slice(2, 4)].filter(Boolean);
  }
  if (l2) return [l1, l2];
  return _splitTwo(l1);
});
/** 4.0 previewFontSize = font_size × previewWidth/1080（.pv-cover 宽 260）；
 *  previewTextY = y × BASE_SCALE（绝对 px，X/Y 同一个缩放比）。 */
const PREVIEW_W = 260;
const BASE_SCALE = PREVIEW_W / 1080;
/** ADR-0096：字号/逐行 y 只读插件 preview（fs/ys），不再乘 f.style.size
 *  ——那个缩放没有任何出图对应项，正是「预览的字比成品大/小」的根因。 */
const previewLineStyles = computed(() => {
  const k: any = m.previewOf(f.titleKind)
    || { fs: coverLayout.value.size || 250, ys: coverLayout.value.y || [800] };
  const ys: number[] = Array.isArray(k.ys) && k.ys.length
    ? k.ys : (Array.isArray(coverLayout.value.y) ? coverLayout.value.y : [800]);
  const avail = PREVIEW_W - 20;
  return previewLines.value.map((line, i) => {
    const eq = Array.from(line).reduce((a, ch) => a + _cw(ch), 0) / 5;
    let fs = (Number(k.fs) || 250) / 1080 * PREVIEW_W;
    if (eq > 0 && eq * fs > avail) fs = Math.max(10, avail / eq);
    const y = ys[Math.min(i, ys.length - 1)] ?? ys[0];
    return { fontSize: fs.toFixed(1) + 'px', top: (y * BASE_SCALE).toFixed(1) + 'px' };
  });
});
/** ADR-0096：叠字样式读插件 layout，与 cover_worker 命中契约时的
 *  c1/ow/stroke_col/shadow_on 同源；不再用共用字幕样式 f.style。 */
const overlayStyle = computed(() => {
  const lay = coverLayout.value;
  const sw = Math.max(0, Math.min(Number(lay.stroke) || 0, 20)) * BASE_SCALE;
  const sc = String(lay.strokeColor || '#000000');
  const sh = lay.shadow !== false;
  return {
    fontFamily: 'inherit' as const,
    color: String(lay.color || '#FFFFFF'),
    WebkitTextStroke: sw > 0 ? `${sw.toFixed(2)}px ${sc}` : '0px transparent',
    textShadow: sh
      ? `${(8 * BASE_SCALE).toFixed(1)}px ${(10 * BASE_SCALE).toFixed(1)}px 0 rgba(0,0,0,.85)`
      : 'none',
    textAlign: 'center' as const,
    wordBreak: 'break-word' as const,
    padding: '0 10px',
  };
});
async function doGenCover() {
  // 4.0 coverMake：封面必须先有封面标题。缺输入时给明确指引，而不是
  // 提交一个必然被判「示意占位」的任务再报一句无关的错。
  if (!f.titles.length && !String(f.cover.title1 || '').trim()
      && !String(f.cover.title2 || '').trim()) {
    f.say('请先到第②章「标题话题」生成标题，或在此填写封面文字，再生成封面', 'error');
    return;
  }
  await f.genCover();
}
</script>

<template>
  <div class="u-grid2">
    <!-- 模板选择 + 封面文字 + 底图来源：极简主画布 -->
    <div class="u-col">
      <section class="card u-card">
        <div class="u-h"><span class="bar" /><h2>封面制作</h2>
          <span class="state" :class="f.cover.generated ? 'ok' : ''">{{ f.cover.generated ? '封面已生成' : '待生成' }}</span></div>
        <div class="u-mini" style="margin-bottom:10px">顺序：选模板 → 确认封面文字 → 选底图 → 生成封面。文字默认取第②章「标题话题」的标题；底图默认取视频人物第一帧（不带任何文字）。</div>

        <div class="u-sec">模板选择 <span class="mini">{{ coverPlugins.length }} 套 · 点击即时预览</span></div>
        <div class="cover-tpl-grid" :style="{ '--tpl-cols': gridCols }">
          <div v-for="t in coverPlugins" :key="t.id" class="cover-template-card"
               :class="{ 'is-active': f.titleKind === t.titleKind }"
               :title="(t.name || '') + (t.desc ? ' · ' + t.desc : '')"
               @click="applyTemplate(t)">
            <div class="tpl-box">
              <img :src="t.cardUrl || t.url" :alt="t.name" class="cover-img" />
            </div>
            <span class="cover-tpl-name">{{ t.titleKind || t.name }}</span>
          </div>
          <div v-if="!coverPlugins.length" class="u-empty" style="grid-column:1/-1">暂无模板</div>
        </div>

        <div class="u-sec" style="margin-top:16px">封面文字</div>
        <div class="u-row2">
          <div class="u-field"><label>第一行</label><input v-model="f.cover.title1" class="u-inp" type="text" :placeholder="f.titles[0] || '留空自动取第②章第①条标题'" @input="markDirty()" /></div>
          <div class="u-field"><label>第二行</label><input v-model="f.cover.title2" class="u-inp" type="text" :placeholder="f.titles[1] || '留空自动取第②章第②条标题'" @input="markDirty()" /></div>
        </div>

        <div class="u-sec" style="margin-top:10px">底图来源</div>
        <div class="u-tabs">
          <button :class="{ on: f.cover.bgSource !== '自定义' }" @click="setBg('形象封面')">视频首帧（默认）</button>
          <button :class="{ on: f.cover.bgSource === '自定义' }" @click="setBg('自定义')">自定义图片</button>
        </div>
        <div class="u-btns" v-if="f.cover.bgSource === '自定义'">
          <button class="btn sm" @click="bgInput?.click()">{{ f.cover.customBg ? '重新选择图片' : '选择图片' }}</button>
          <input ref="bgInput" type="file" accept=".jpg,.jpeg,.png" hidden @change="uploadBg" />
          <span class="u-mini">{{ f.cover.customBg ? '已选择自定义图片' : '未选择图片' }}</span>
        </div>
        <div v-else class="u-mini">取第③章口播视频人物的第一帧，画面不含字幕、标题等任何文字。</div>

        <div class="u-btns" style="margin-top:12px">
          <button class="btn primary" @click="doGenCover()">生成封面</button>
        </div>
      </section>
    </div>

    <!-- 4.0 coverMake：实时预览（底图＝视频人物第一帧，叠字＝插件版式） -->
    <div class="u-col">
      <section class="card u-card">
        <div class="u-h"><span class="bar" /><h2>实时预览</h2>
          <span class="state" :class="f.cover.generated ? 'ok' : ''">{{ f.cover.generated ? '已是成品' : '预览中' }}</span></div>
        <div class="pv-wrap">
          <div class="u-preview pv-cover">
            <img v-if="previewIsProduct" :src="productUrl" alt="封面成品" />
            <img v-else-if="previewCustom" :src="f.cover.customBg" alt="自定义背景" />
            <video v-else-if="previewVideoSrc" :src="previewVideoSrc + '#t=0.1'"
                   preload="metadata" muted playsinline
                   @loadedmetadata="onFirstFrame" @loadeddata="onFirstFrame"></video>
            <div v-else class="u-empty" style="border:0">第③章生成口播视频后，此处显示视频人物第一帧</div>
            <!-- 与 cover_worker 的 bottom gradient 同口径：下半部渐暗保证白字可读 -->
            <div v-if="!previewIsProduct" class="pv-plate"></div>
            <div v-if="!previewIsProduct" class="overlay" :style="overlayStyle">
              <div v-for="(line, i) in previewLines" :key="i" class="pv-line" :style="previewLineStyles[i]">{{ line }}</div>
            </div>
          </div>
        </div>
        <div class="u-mini" style="margin-top:10px">共 {{ coverPlugins.length }} 套封面模板，每套定义标题排版与叠字样式：二字为 2 个超大字、四字为两行各 2 个大字、短句为两行中小字；底图统一取视频人物第一帧（可在左侧换自定义图片）。四字标题默认取两行各前 2 字，可在左侧「封面文字」直接改成你要的 4 个字；预览与点「生成封面」出的图用同一份模板配方。</div>
      </section>
    </div>
  </div>
</template>

<style scoped>
/* 4.0 coverMake-CJuAwP0W.css 的 .cover-template-card / .is-active 语义，
   颜色改用本项目主题变量，保证 6 主题一致，不引入 4.0 硬编码色。 */
.cover-tpl-grid{display:grid;grid-template-columns:repeat(var(--tpl-cols,4),1fr);gap:11px;margin-bottom:6px}
.cover-template-card{display:flex;flex-direction:column;align-items:center;padding:10px;
  border:1px solid var(--rule);border-radius:8px;background:var(--panel2);cursor:pointer;
  transition:border-color .18s ease,background-color .18s ease,box-shadow .18s ease,transform .18s ease}
.cover-template-card:hover,.cover-template-card.is-active{
  border-color:var(--seal-line);background:var(--seal-soft);
  box-shadow:0 10px 22px rgba(15,23,42,.07);transform:translateY(-1px)}
.tpl-box{position:relative;width:100%;aspect-ratio:3/4;border-radius:8px;overflow:hidden;
  background:var(--bg2);box-shadow:0 8px 18px rgba(15,23,42,.12)}
.cover-img{width:100%;height:100%;object-fit:cover;display:block}
.cover-tpl-name{font-size:11.5px;color:var(--ink2);margin-top:8px;text-align:center;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:100%}
/* 实时预览：与出图同 9:16，铺满不裁切，文字限制在画面内 */
.pv-wrap{display:flex;justify-content:center;padding:4px 0}
.pv-cover{width:min(100%,260px);aspect-ratio:9/16;min-height:0;padding:0}
.pv-cover>img,.pv-cover>video{width:100%;height:100%;object-fit:cover;border-radius:2px;display:block}
/* ADR-0096：与 cover_worker 的 grad（H*0.45 起、底部 alpha 200/255）同口径 */
.pv-plate{position:absolute;inset:0;pointer-events:none;
  background:linear-gradient(to bottom,transparent 45%,rgba(0,0,0,.78) 100%)}
.pv-cover .overlay{position:absolute;inset:0;z-index:2}
.pv-line{position:absolute;left:8px;right:8px;line-height:1.15;white-space:pre-line}
@media (max-width:720px){.cover-tpl-grid{grid-template-columns:repeat(2,1fr)}}
</style>
