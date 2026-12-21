<script setup lang="ts">
/**
 * 素材库 · 留白叙事 v1.3（ADR-0021 / ADR-0060 背景音乐独立分区 / ADR-0077 真实比例）
 * v1.3：不再统一 4:3 取景框 + object-fit:cover。素材卡片与预览一律按素材本身
 * 真实宽高比展示、不裁切：图片由 <img> intrinsic ratio 自然撑开；视频由
 * loadedmetadata 探测 videoWidth/videoHeight 后设 aspect-ratio；音频无宽高，
 * 给一个紧凑的 16/9 波形盒。复刻 4.0 `index-mnQSHh_k.js` 的
 * detectListOrientations / detectAssetOrientation / handleImageLoad /
 * handleVideoMetadata：真实探测方向并写回，替换按文件名猜的静态 orientation，
 * 让「横屏/竖屏」筛选、计数与元信息文字都反映素材真值。
 * 页头 / 筛选 / 素材网格 / 我导入的 四级层次、筛选/导入/重命名/删除/刷新全部保留。
 * 预览统一走 MediaPreview（影院播放器 + 文件信息面板）。
 * 资产分家：声音 / 形象 / 剪辑模板在各自入口单独维护，素材库只收通用素材
 * （仅前端按 catalog group 过滤，不删文件、不改后端、不动任何数据）。
 */
import { computed, nextTick, ref, watch } from 'vue';
import { useMedia } from '../stores/media';
import { useRoute } from 'vue-router';
import { useSession } from '../stores/session';
import MediaPreview from '../components/MediaPreview.vue';

const m = useMedia();
const s = useSession();
const filter = ref<'all' | 'landscape' | 'portrait' | 'image' | 'video' | 'audio'>('all');
const fileInput = ref<HTMLInputElement | null>(null);
const preview = ref<any>(null);
const renameOpen = ref(false);
const renameRel = ref('');
const renameName = ref('');
const importing = ref(false);
const ownOpen = ref(false);
const route = useRoute();
// 4.0 listBackgroundMusic: BGM maintained separately; clip page only picks.
const bgmOpen = ref(route.query.bgm === '1');
const bgmInput = ref<HTMLInputElement | null>(null);
const BGM_EXT = ['mp3', 'wav', 'm4a', 'aac', 'flac', 'ogg'];
const bgmList = computed(() => (m.catalog.items || []).filter(
  x => BGM_EXT.includes(x.ext) && (x.group === 'bgm' || x.group === 'uploads')));

const IMG = ['png', 'jpg', 'jpeg', 'webp', 'gif', 'ico'];
const VID = ['mp4', 'mov', 'mkv', 'avi'];
const AUD = ['mp3', 'wav', 'm4a'];
const MEDIA_EXTS = [...IMG, ...VID, ...AUD];
/** 声音、形象、剪辑/封面模板各有独立维护入口：对齐 4.0 projectShell.menu
 *  （数字人管理 / 声音克隆 / 素材库 平级）与 videoClip 的 getClipTemplateList，
 *  通用素材库只收通用素材，不混入资产类文件。仅前端过滤，不删任何数据。 */
const ASSET_GROUPS = ['voices', 'voice_samples', 'avatars', 'cover_templates'];
const bgmIds = computed(() => new Set(bgmList.value.map(x => x.id)));
const all = computed(() => (m.catalog.items || []).filter(
  a => MEDIA_EXTS.includes(a.ext) && !ASSET_GROUPS.includes(a.group) && !bgmIds.value.has(a.id)));
const own = computed(() => all.value.filter(a => a.editable));
const counts = computed(() => ({
  image: all.value.filter(a => IMG.includes(a.ext)).length,
  video: all.value.filter(a => VID.includes(a.ext)).length,
}));

/** ADR-0077：4.0 detectAssetOrientation 的真实探测结果（id → 方向 / 宽高比）。
 *  后端 catalog 的 orientation 是按文件名猜的静态值，竖屏素材全被标成横屏，
 *  不作展示与筛选依据；只在探测尚未完成时作回落。 */
const detected = ref<Record<string, string>>({});
const ratios = ref<Record<string, string>>({});
function setOrientation(id: string, w: number, h: number) {
  if (!w || !h) return;
  detected.value = { ...detected.value, [id]: w > h ? 'landscape' : 'portrait' };
  ratios.value = { ...ratios.value, [id]: `${w} / ${h}` };
}
function orientOf(a: any) { return detected.value[a.id] || a.orientation || 'landscape'; }
/** 视频/音频盒用真实宽高比；图片由 intrinsic ratio 撑开，不需要这个值。 */
function ratioOf(a: any) { return ratios.value[a.id] || ''; }
function onImgLoad(a: any, e: Event) {
  const im = e.target as HTMLImageElement;
  setOrientation(a.id, im.naturalWidth, im.naturalHeight);
}
/** 4.0 handleVideoMetadata：真实方向 + 首帧锚点，两者都在 loadedmetadata 拿到。 */
function onVidMeta(a: any, e: Event) {
  const v = e.target as HTMLVideoElement;
  setOrientation(a.id, v.videoWidth, v.videoHeight);
  try { if (v.readyState >= 1 && v.currentTime < 0.05) v.currentTime = 0.1; } catch { /* 忽略 */ }
}
/** 4.0 detectListOrientations：列表取回后逐项预探测，避免懒加载导致筛选抖动。 */
function detectListOrientations(items: any[]) {
  items.forEach(a => {
    if (detected.value[a.id]) return;
    if (isVid(a)) {
      const v = document.createElement('video');
      v.preload = 'metadata'; v.muted = true; v.playsInline = true;
      v.onloadedmetadata = () => {
        setOrientation(a.id, v.videoWidth, v.videoHeight);
        v.removeAttribute('src'); v.load();
      };
      v.src = a.url; v.load();
    } else if (isImg(a)) {
      const im = new Image();
      im.onload = () => setOrientation(a.id, im.naturalWidth, im.naturalHeight);
      im.src = a.url;
    }
  });
}
watch(() => all.value.map(a => a.id).join('|'),
      () => { nextTick(() => detectListOrientations(all.value)); }, { immediate: true });

const list = computed(() => all.value.filter(a => {
  if (filter.value === 'landscape') return orientOf(a) === 'landscape';
  if (filter.value === 'portrait') return orientOf(a) === 'portrait';
  if (filter.value === 'image') return IMG.includes(a.ext);
  if (filter.value === 'video') return VID.includes(a.ext);
  if (filter.value === 'audio') return AUD.includes(a.ext);
  return true;
}));
const FILTERS = [
  { k: 'all', t: '全部', n: () => all.value.length },
  { k: 'image', t: '图片', n: () => counts.value.image },
  { k: 'video', t: '视频', n: () => counts.value.video },
  { k: 'landscape', t: '横屏', n: () => all.value.filter(a => orientOf(a) === 'landscape').length },
  { k: 'portrait', t: '竖屏', n: () => all.value.filter(a => orientOf(a) === 'portrait').length },
];

function isImg(a: any) { return IMG.includes(a.ext); }
function isVid(a: any) { return VID.includes(a.ext); }
function isAud(a: any) { return AUD.includes(a.ext); }
function typeText(a: any) { return isVid(a) ? '视频' : isImg(a) ? '图片' : isAud(a) ? '音频' : '文件'; }
function sizeText(a: any) {
  const n = Number(a.size || 0);
  return n > 1024 * 1024 ? (n / 1024 / 1024).toFixed(1) + ' MB' : (n / 1024).toFixed(0) + ' KB';
}
/** 媒体片段锚点让浏览器渲染首帧，而不是留一个纯黑块 */
function frameUrl(a: any) { return a.url + '#t=0.1'; }

async function onFiles(e: Event) {
  const files = Array.from((e.target as HTMLInputElement).files || []);
  if (!files.length) return;
  importing.value = true;
  let ok = 0, fail = 0;
  for (const file of files) {
    try { await m.importFile(file); ok++; } catch { fail++; }
  }
  importing.value = false;
  s.say(`成功导入 ${ok} 个，失败 ${fail} 个素材`);
  (e.target as HTMLInputElement).value = '';
}
async function onBgmFiles(e: Event) {
  const files = Array.from((e.target as HTMLInputElement).files || []);
  if (!files.length) return;
  importing.value = true;
  let ok = 0, fail = 0;
  for (const file of files) {
    try { await m.importFile(file); ok++; } catch { fail++; }
  }
  importing.value = false;
  s.say(`已导入 ${ok} 首背景音乐，失败 ${fail} 个`);
  (e.target as HTMLInputElement).value = '';
}
function openRename(a: any) {
  if (!a.editable) { s.say('内置素材只读，仅可重命名导入的素材'); return; }
  renameRel.value = a.rel || ''; renameName.value = a.name; renameOpen.value = true;
}
async function doRename() { await m.rename(renameRel.value, renameName.value); renameOpen.value = false; s.say('重命名成功'); }
async function delAsset(a: any) {
  if (!a.editable) { s.say('内置素材只读，仅可删除导入的素材'); return; }
  await m.remove(a.rel || ''); s.say('删除成功');
}
async function refresh() { await m.reload(); s.say('素材列表已刷新'); }
</script>

<template>
  <div class="assets">
    <!-- 一级：页头 -->
    <header class="pg-head">
      <div>
        <span class="eyebrow">ASSET LIBRARY</span>
        <h1>素材库</h1>
        <p class="lede">本机通用素材，按类型与方向检索；声音、形象、剪辑模板与背景音乐在各自入口单独维护，不在此列。</p>
      </div>
      <span class="spacer" />
      <div class="pg-acts">
        <button class="btn primary" :disabled="importing" @click="fileInput?.click()">
          {{ importing ? '导入中…' : '+ 导入素材' }}
        </button>
        <input ref="fileInput" type="file" multiple accept="image/*,video/*,audio/*,.srt,.ttf,.otf" hidden @change="onFiles" />
        <button class="btn" @click="refresh">刷新</button>
      </div>
    </header>

    <!-- 二级：统计条 -->
    <div class="stat-bar">
      <div class="stat"><b>{{ all.length }}</b><span>素材总数</span></div>
      <div class="stat"><b>{{ counts.image }}</b><span>图片</span></div>
      <div class="stat"><b>{{ counts.video }}</b><span>视频</span></div>
      <div class="stat"><b>{{ own.length }}</b><span>我导入的</span></div>
      <span class="stat-note">只读内置素材 · 导入素材可重命名与删除</span>
    </div>

    <!-- 三级：筛选 -->
    <div class="filter-bar">
      <button v-for="f in FILTERS" :key="f.k" class="fchip" :class="{ on: filter === f.k }"
              @click="filter = f.k as any">
        {{ f.t }}<i>{{ f.n() }}</i>
      </button>
      <span class="spacer" />
      <span class="fcount">{{ list.length }} 个匹配</span>
    </div>

    <!-- 四级：按素材真实宽高比的自适应网格 -->
    <div v-if="list.length" class="asset-grid">
      <div v-for="a in list" :key="a.id" class="acard" @click="preview = a">
        <div class="ashot" :style="isImg(a) ? undefined : { aspectRatio: ratioOf(a) || '16 / 9' }">
          <img v-if="isImg(a)" :src="a.url" :alt="a.name" loading="lazy" @load="onImgLoad(a, $event)" />
          <video v-else-if="isVid(a)" :src="frameUrl(a)" preload="metadata" muted playsinline
                 @loadedmetadata="onVidMeta(a, $event)" />
          <div v-else-if="isAud(a)" class="awave" aria-hidden="true">
            <span v-for="i in 18" :key="i" :style="{ height: (8 + ((i * 29) % 26)) + 'px' }" />
          </div>
          <div v-else class="afile">{{ a.ext.toUpperCase() }}</div>

          <span class="atype" :class="isVid(a) ? 'v' : isAud(a) ? 'a' : ''">{{ typeText(a) }}</span>
          <span v-if="isVid(a)" class="aplay" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="13" height="13"><path d="M8 5.5v13l11-6.5z" fill="currentColor" /></svg>
          </span>
          <span v-if="a.editable" class="adel" title="删除" @click.stop="delAsset(a)">×</span>
        </div>
        <div class="ameta">
          <div class="aname" :title="a.name">{{ a.name }}</div>
          <div class="asub">{{ a.ext.toUpperCase() }} · {{ sizeText(a) }} · {{ orientOf(a) === 'portrait' ? '竖屏' : '横屏' }}</div>
        </div>
      </div>
    </div>
    <div v-else class="empty">没有匹配的素材 · 换个筛选条件，或导入新素材</div>

    <!-- 背景音乐独立分区：成片页「直接选用」，此处单独维护 -->
    <section class="own" :class="{ open: bgmOpen }">
      <button class="own-cap" @click="bgmOpen = !bgmOpen">
        <span class="own-bar" />
        <b>背景音乐</b><span class="own-n">{{ bgmList.length }}</span>
        <span class="spacer" />
        <span class="own-hint">视频剪辑页直接选用 · 此处单独维护</span>
        <span class="own-arrow">{{ bgmOpen ? '−' : '+' }}</span>
      </button>
      <div v-if="bgmOpen" class="own-body">
        <div class="u-btns" style="margin:12px 0">
          <button class="btn sm" :disabled="importing" @click="bgmInput?.click()">+ 导入背景音乐</button>
          <input ref="bgmInput" type="file" multiple accept="audio/*,.mp3,.wav,.m4a,.aac,.flac,.ogg" hidden @change="onBgmFiles" />
          <span class="u-mini">支持 MP3 / WAV / M4A 等；导入后即可在第④章「视频剪辑」下拉直接选用</span>
        </div>
        <table class="u-table">
          <thead><tr><th>名称</th><th>格式</th><th>大小</th><th>来源</th><th style="width:230px">操作</th></tr></thead>
          <tbody>
            <tr v-for="x in bgmList" :key="x.id">
              <td>{{ x.name }}</td><td>{{ x.ext.toUpperCase() }}</td><td>{{ sizeText(x) }}</td>
              <td>{{ x.group === 'bgm' ? '随包内置' : '我导入的' }}</td>
              <td>
                <audio :src="x.url" controls preload="none" style="height:28px;vertical-align:middle"></audio>
                <button v-if="x.editable" class="btn sm" @click="openRename(x)">重命名</button>
                <button v-if="x.editable" class="btn ghost sm" @click="delAsset(x)">删除</button>
              </td>
            </tr>
            <tr v-if="!bgmList.length"><td colspan="5" class="u-mini">暂无背景音乐</td></tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- 独立分层：我导入的（默认折叠，不再与素材网格抢视觉） -->
    <section class="own" :class="{ open: ownOpen }">
      <button class="own-cap" @click="ownOpen = !ownOpen">
        <span class="own-bar" />
        <b>我导入的</b><span class="own-n">{{ own.length }}</span>
        <span class="spacer" />
        <span class="own-hint">{{ ownOpen ? '收起' : '展开管理' }}</span>
        <span class="own-arrow">{{ ownOpen ? '−' : '+' }}</span>
      </button>
      <div v-if="ownOpen" class="own-body">
        <table class="u-table">
          <thead><tr><th>素材名称</th><th>格式</th><th>大小</th><th>方向</th><th style="width:200px">操作</th></tr></thead>
          <tbody>
            <tr v-for="a in own" :key="a.id">
              <td>{{ a.name }}</td><td>{{ a.ext }}</td><td>{{ sizeText(a) }}</td>
              <td>{{ orientOf(a) === 'portrait' ? '竖屏' : '横屏' }}</td>
              <td><button class="btn sm" @click="preview = a">预览</button>
                  <button class="btn ghost sm" @click="openRename(a)">重命名</button>
                  <button class="btn ghost sm" @click="delAsset(a)">删除</button></td>
            </tr>
            <tr v-if="!own.length"><td colspan="5" class="u-mini">暂无导入素材</td></tr>
          </tbody>
        </table>
      </div>
    </section>

    <MediaPreview v-if="preview" :asset="preview" @close="preview = null" />

    <div v-if="renameOpen" class="u-mask" @click.self="renameOpen = false">
      <div class="u-modal">
        <div class="u-modal-h"><h3>重命名</h3><button @click="renameOpen = false">×</button></div>
        <div class="u-modal-b"><div class="u-field"><label>素材名称</label><input v-model="renameName" class="u-inp" type="text" /></div></div>
        <div class="u-modal-f"><button class="btn" @click="renameOpen = false">取消</button><button class="btn primary" @click="doRename">确定</button></div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.assets{display:flex;flex-direction:column;gap:16px;max-width:1400px;width:100%}
.eyebrow{display:block;font-size:10.5px;letter-spacing:.22em;color:var(--ink3);font-family:var(--num);margin-bottom:8px}
.pg-head{display:flex;align-items:flex-end;gap:20px;flex-wrap:wrap}
.pg-head h1{margin:0;font-size:30px;line-height:1.25}
.lede{margin:8px 0 0;color:var(--ink2);font-size:12.5px;line-height:1.8}
.pg-acts{display:flex;gap:9px;align-items:center}
.spacer{flex:1}

/* 统计条：数字 + 细线分隔，建立层次 */
.stat-bar{display:flex;align-items:center;gap:0;background:var(--sheet);border:1px solid var(--rule);border-radius:var(--radius);padding:14px 18px;flex-wrap:wrap}
.stat{display:flex;flex-direction:column;gap:1px;padding:0 22px;border-right:1px solid var(--rule);min-width:86px}
.stat:first-child{padding-left:0}
.stat b{font-family:var(--num);font-size:22px;font-weight:400;color:var(--tx);line-height:1.1}
.stat span{font-size:10.5px;color:var(--ink3);letter-spacing:.06em}
.stat:first-child b{color:var(--seal)}
.stat-note{margin-left:auto;font-size:11px;color:var(--ink3);padding-left:16px}

/* 筛选 */
.filter-bar{display:flex;align-items:center;gap:7px;flex-wrap:wrap}
.fchip{display:flex;align-items:center;gap:7px;padding:5px 12px;font-size:12px;color:var(--ink3);
  border:1px solid var(--rule2);border-radius:2px;transition:.18s ease;background:transparent}
.fchip:hover{color:var(--tx);border-color:var(--rule2);background:var(--panel2)}
.fchip.on{color:var(--solid-tx);background:var(--solid);border-color:var(--solid)}
.fchip i{font-style:normal;font-family:var(--num);font-size:10.5px;opacity:.7}
.fcount{font-size:11.5px;color:var(--ink3);font-family:var(--num)}

/* ADR-0077 真实比例：卡片不再统一 4:3 取景框。
   图片由 intrinsic ratio 撑开（width:100%;height:auto），视频由 loadedmetadata
   探测出的真实宽高比撑开，audio/other 兜一个紧凑 16/9；全部 contain 不裁切。
   4.0 `index-Bxgqs4FX.css` 的 .card-list 也是 align-items:start（卡片不等高）。 */
.asset-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(184px,1fr));gap:13px;align-items:start}
.acard{background:var(--sheet);border:1px solid var(--rule);border-radius:var(--radius);overflow:hidden;
  cursor:pointer;min-width:0;transition:border-color .18s ease,box-shadow .18s ease,transform .18s ease}
.acard:hover{border-color:var(--rule2);box-shadow:var(--shadow-card);transform:translateY(-2px)}
.ashot{position:relative;background:var(--stage);overflow:hidden;min-height:72px}
.ashot img,.ashot video{width:100%;height:auto;object-fit:contain;display:block}
.ashot video{pointer-events:none}
.awave{width:100%;height:100%;display:flex;align-items:center;justify-content:center;gap:3px;background:var(--stage)}
.awave span{width:3px;background:var(--seal);opacity:.65;border-radius:2px}
.afile{width:100%;height:100%;display:flex;align-items:center;justify-content:center;
  font-family:var(--num);font-size:22px;letter-spacing:.1em;color:rgba(242,238,229,.6)}
.atype{position:absolute;left:8px;top:8px;padding:2px 7px;font-size:10px;border-radius:1px;
  background:rgba(20,19,17,.78);color:#F2EEE5;letter-spacing:.06em}
.atype.v{background:rgba(178,58,46,.9)}
.atype.a{background:rgba(62,99,86,.9)}
.aplay{position:absolute;right:8px;bottom:8px;width:26px;height:26px;border-radius:50%;
  display:flex;align-items:center;justify-content:center;background:rgba(242,238,229,.92);color:#141311}
.adel{position:absolute;right:7px;top:7px;width:20px;height:20px;border-radius:2px;
  display:none;align-items:center;justify-content:center;background:var(--sheet);
  color:var(--seal);border:1px solid var(--rule2);font-size:14px;line-height:1}
.acard:hover .adel{display:flex}
.adel:hover{background:var(--solid);color:var(--solid-tx)}
.ameta{padding:9px 11px 10px}
.aname{font-size:12.5px;color:var(--tx);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.asub{margin-top:2px;font-size:10.5px;color:var(--ink3);font-family:var(--num);letter-spacing:.03em}
.empty{padding:56px 0;text-align:center;color:var(--ink3);font-size:13px;border:1px dashed var(--rule2);border-radius:var(--radius)}

/* 我导入的：折叠分区 */
.own{background:var(--sheet);border:1px solid var(--rule);border-radius:var(--radius);overflow:hidden}
.own-cap{display:flex;align-items:center;gap:10px;width:100%;padding:13px 16px;text-align:left}
.own-cap:hover{background:var(--panel2)}
.own-bar{width:12px;height:2px;background:var(--seal);flex:none}
.own-cap b{font-family:var(--serif);font-size:14px;font-weight:600}
.own-n{font-family:var(--num);font-size:11px;color:var(--seal)}
.own-hint{font-size:11.5px;color:var(--ink3)}
.own-arrow{font-family:var(--num);font-size:16px;color:var(--seal);width:16px;text-align:center}
.own-body{padding:0 16px 16px;border-top:1px solid var(--rule)}
@media (max-width:620px){.pg-head h1{font-size:26px}.stat{padding:0 14px;min-width:70px}.stat-note{display:none}.asset-grid{grid-template-columns:repeat(2,1fr)}}
</style>
