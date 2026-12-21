<script setup lang="ts">
/**
 * 数字人形象库 · 留白叙事 v1.3（ADR-0045）
 * 库内是竖屏口播视频：主舞台 + 片段条，导入 / 重命名 / 删除 / 刷新能力全部保留。
 * v1.3：数字人没有封面（口播片段本身即素材），一律显示视频第一帧：
 *   片段条优先 <video> 首帧、主舞台不叠加 poster、导入时不再自动塞静态封面。
 *   已有数据里的 cover 字段保持原样不动（不覆盖用户数据），只是前端不再读取。
 */
import { computed, ref, watch } from 'vue';
import { useMedia } from '../stores/media';
import { useSession } from '../stores/session';
import MediaPlayer from '../components/MediaPlayer.vue';
import MediaPreview from '../components/MediaPreview.vue';

const m = useMedia();
const s = useSession();
const fileInput = ref<HTMLInputElement | null>(null);
const importOpen = ref(false);
const editOpen = ref(false);
const preview = ref<any>(null);
const form = ref({ name: '', videoUrl: '', kind: '免训练数字人', gender: 'auto' });
const edit = ref({ id: '', name: '', gender: 'unknown' });
/** 性别词表：形象性别决定「音色能不能配这张脸」，必须可看可改。 */
const GENDERS: { key: string; word: string }[] = [
  { key: 'male', word: '男性' },
  { key: 'female', word: '女性' },
  { key: 'unknown', word: '未确定' },
];
function genderWord(g: any) {
  return GENDERS.find(x => x.key === String(g || ''))?.word || '未确定';
}

const avatars = computed(() => m.state.avatars || []);
const selectedId = ref('');
watch(avatars, (list) => {
  if (!list.find(a => a.id === selectedId.value)) selectedId.value = list[0]?.id || '';
}, { immediate: true });
const cur = computed(() => avatars.value.find(a => a.id === selectedId.value) || avatars.value[0] || null);
const curIndex = computed(() => cur.value ? avatars.value.indexOf(cur.value) : -1);

async function refresh() { await m.reload(); s.say('形象列表已刷新'); }
async function onVideo(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0];
  if (!file) return;
  // 图片形象：本机引擎会先给照片加轻微头部动作，再驱动唇形。
  // 但静态照片没有口型运动先验，引擎只能给出小幅抿嘴 —— 要自然口型请传视频。
  if (/\.(png|jpe?g|webp)$/i.test(file.name)) {
    const it = await m.importFile(file);
    form.value.videoUrl = it.url;
    if (!form.value.name) form.value.name = file.name.replace(/\.[^.]+$/, '');
    s.say('已导入图片：口型幅度有限，要更自然的口型请上传一段正面口播视频');
    return;
  }
  if (!/\.(mp4|mov|mkv|avi|webm|flv|wmv|m4v)$/i.test(file.name)) { s.say('仅支持视频（mp4 / mov / mkv / avi / webm）或图片（png / jpg）'); return; }
  const it = await m.importFile(file);
  form.value.videoUrl = it.url;
  if (!form.value.name) form.value.name = file.name.replace(/\.[^.]+$/, '');
  s.say('已导入本地视频');
}
async function saveAvatar() {
  const f = form.value;
  if (!/^[\u4e00-\u9fa5A-Za-z0-9]+$/.test(f.name)) { s.say('数字人名称只能包含中文、英文和数字'); return; }
  if (!f.videoUrl) { s.say('请先选择本地视频或图片文件'); return; }
  // gender 只在用户显式选择时传；'auto' 交给后端按名称推断。
  const extra: Record<string, any> = { video: f.videoUrl, kind: f.kind };
  if (f.gender !== 'auto') extra.gender = f.gender;
  const added = await m.addAvatar(f.name, extra);
  if (added?.id) selectedId.value = added.id;
  const quality = added?.quality;
  if (quality?.status === 'warning') {
    s.say(`数字人已保存；${quality.warnings.join('；')}`, '', 6500);
  } else if (quality?.status === 'unavailable') {
    s.say('数字人已保存；自动质检暂不可用', '', 5000);
  } else {
    s.say('保存数字人成功 · 分辨率与光线正常');
  }
  importOpen.value = false;
  form.value = { name: '', videoUrl: '', kind: '免训练数字人', gender: 'auto' };
}
function openEdit(a: any) {
  edit.value = { id: a.id, name: a.name, gender: String(a.gender || 'unknown') };
  editOpen.value = true;
}
async function doRename() {
  if (!/^[\u4e00-\u9fa5A-Za-z0-9]+$/.test(edit.value.name)) { s.say('数字人名称只能包含中文、英文和数字'); return; }
  const a = avatars.value.find(x => x.id === edit.value.id);
  if (a) { a.name = edit.value.name; await m.save(); s.say('重命名成功'); }
  editOpen.value = false;
}
/** 性别与名称分开存：显式设置后后端不再按名称推断覆盖。 */
async function setGender(a: any, gender: string) {
  await m.setAvatarGender(a.id, gender);
  s.say(`已将「${a.name}」标记为${genderWord(gender)}`);
}
async function del(a: any) { await m.delAvatar(a.id); s.say('删除成功'); }
function openPreview(a: any) {
  preview.value = {
    name: a.name, url: a.video || '', ext: 'mp4', size: 0,
    orientation: 'portrait', cover: '', license: 'unverified',
    rel: a.video || '',
  };
}
function frameUrl(a: any) { return a.video ? a.video + '#t=0.1' : ''; }
function qualityText(q: any) {
  if (q?.status === 'pass') return `${q.width}×${q.height} · 分辨率与光线正常`;
  if (q?.status === 'warning') return (q.warnings || []).join('；');
  return '自动质检不可用 · 可继续使用';
}
function onFrame(e: Event) {
  const v = e.target as HTMLVideoElement;
  try { if (v.readyState >= 1 && v.currentTime < 0.05) v.currentTime = 0.1; } catch { /* 忽略 */ }
}
</script>

<template>
  <div class="avatars">
    <header class="pg-head">
      <div>
        <span class="eyebrow">AVATAR LIBRARY</span>
        <h1>数字人形象库</h1>
        <p class="lede">{{ avatars.length }} 段口播视频 · 选中一段，在主舞台预览与核对。</p>
      </div>
      <span class="spacer" />
      <div class="pg-acts">
        <button class="btn primary" data-guide="human-import" @click="importOpen = true">+ 导入数字人</button>
        <button class="btn" @click="refresh">刷新</button>
      </div>
    </header>

    <!-- 观感分水岭：真人视频底片会带真实眨眼/手势；照片只能做静态口播（只改嘴）。
         这条提示常驻，不靠导入后的一次性 toast，避免客户拿照片出片后觉得「假」。
         必须放在 v-if / v-else 之外：中间插元素会打断 v-else 的相邻关系。 -->
    <p class="lede" style="margin: 6px 0 12px">
      导入一段 <b>10~20 秒正面真人视频</b>（手机竖拍即可）效果最好：真眨眼、真手势。
      只导入照片也能出片，但人物不会动、只有嘴在变。
      档位分两级：<b>本地档用于快速预览</b>（零成本），<b>云端档才是交付级</b>（口型张幅足、整脸自然）。
    </p>

    <div v-if="!avatars.length" class="empty">暂无数字人形象 · 点「导入数字人」添加一段口播视频</div>

    <div v-else class="av-layout">
      <!-- 主舞台 -->
      <section class="av-main">
        <div class="av-cap"><span class="own-bar" /><b>主舞台</b>
          <span class="spacer" /><span class="av-cap-n">片段 {{ String(curIndex + 1).padStart(2, '0') }} / {{ String(avatars.length).padStart(2, '0') }}</span></div>
        <div class="av-stage">
          <MediaPlayer v-if="cur?.video" :key="cur.video" :src="cur.video" />
          <div v-else class="av-novideo">这段形象还没有关联视频</div>
        </div>
        <div v-if="cur" class="av-info">
          <div class="av-info-row"><span>名称</span><b>{{ cur.name }}</b></div>
          <div class="av-info-row"><span>类型</span><b>{{ cur.kind || '免训练数字人' }}</b></div>
          <div class="av-info-row"><span>性别</span><b>{{ genderWord(cur.gender) }}<template v-if="cur.gender_source === 'inferred'"> · 按名称推断</template></b></div>
          <div class="av-info-row"><span>视频</span><b :class="cur.video ? 'ok' : 'bad'">{{ cur.video ? '已关联 · 可预览' : '未关联' }}</b></div>
          <div v-if="cur.quality" class="av-info-row"><span>素材检测</span><b :class="cur.quality.status === 'pass' ? 'ok' : (cur.quality.status === 'warning' ? 'bad' : '')">{{ qualityText(cur.quality) }}</b></div>
          <div class="av-info-ops">
            <button class="btn sm" :disabled="!cur.video" @click="openPreview(cur)">独立预览</button>
            <button class="btn ghost sm" @click="openEdit(cur)">重命名</button>
            <button class="btn ghost sm" @click="del(cur)">删除</button>
          </div>
          <div class="av-info-ops">
            <span style="font-size:11px;opacity:.65;align-self:center">性别（决定能配男声还是女声）</span>
            <button v-for="g in GENDERS" :key="g.key" class="btn ghost sm"
                    :class="{ on: String(cur.gender || 'unknown') === g.key }"
                    @click="setGender(cur, g.key)">{{ g.word }}</button>
          </div>
        </div>
      </section>

      <!-- 片段条：3 段口播视频 -->
      <aside class="av-list">
        <div class="av-cap"><span class="own-bar" /><b>口播片段</b>
          <span class="spacer" /><span class="av-cap-n">{{ avatars.length }} 段</span></div>
        <div class="av-segs">
          <div v-for="(a, i) in avatars" :key="a.id" class="av-seg" :class="{ on: a.id === selectedId }"
               @click="selectedId = a.id">
            <div class="av-seg-shot">
              <video v-if="frameUrl(a)" :src="frameUrl(a)" preload="metadata" muted playsinline
                     @loadedmetadata="onFrame" @loadeddata="onFrame" />
              <div v-else class="av-seg-ph">🧑</div>
              <span class="av-seg-num">{{ String(i + 1).padStart(2, '0') }}</span>
              <span class="av-seg-play" title="独立预览" @click.stop="openPreview(a)">
                <svg viewBox="0 0 24 24" width="12" height="12"><path d="M8 5.5v13l11-6.5z" fill="currentColor" /></svg>
              </span>
            </div>
            <div class="av-seg-meta">
              <div class="av-seg-name" :title="a.name">{{ a.name }}</div>
              <div class="av-seg-sub">{{ a.kind || '免训练数字人' }} · {{ a.video ? '视频已关联' : '缺视频' }}</div>
            </div>
            <div class="av-seg-ops">
              <button @click.stop="openEdit(a)" title="重命名">编辑</button>
              <button @click.stop="del(a)" title="删除">删除</button>
            </div>
          </div>
        </div>
        <p class="av-tip">竖屏 9:16 口播素材；片段与主舞台一律显示视频第一帧，按真实比例预览，空格播放 / 暂停，f 全屏。</p>
      </aside>
    </div>

    <MediaPreview v-if="preview" :asset="preview" @close="preview = null" />

    <!-- 导入 -->
    <div v-if="importOpen" class="u-mask" @click.self="importOpen = false">
      <div class="u-modal">
        <div class="u-modal-h"><h3>数字人导入</h3><button @click="importOpen = false">×</button></div>
        <div class="u-modal-b" data-guide="human-form">
          <div class="u-field"><label>数字人名称</label><input v-model="form.name" class="u-inp" type="text" placeholder="中文、英文和数字" /></div>
          <div class="u-field"><label>形象类型</label><select v-model="form.kind" class="u-inp"><option>免训练数字人</option><option>训练数字人</option></select></div>
          <div class="u-field"><label>形象性别 <span class="u-mini">用于匹配音色性别</span></label>
            <select v-model="form.gender" class="u-inp">
              <option value="auto">自动判断（按名称）</option>
              <option value="male">男性</option>
              <option value="female">女性</option>
              <option value="unknown">未确定</option>
            </select></div>
          <div class="u-sec">上传视频</div>
          <p class="av-upload-guide">建议 1080×1920 竖屏、正脸无遮挡、光线均匀；支持视频或一张正面照片。</p>
          <div class="u-btns">
            <button class="btn sm" @click="fileInput?.click()">选择本地视频或图片</button>
            <input ref="fileInput" type="file" accept=".mp4,.mov,.mkv,.avi,.webm,.flv,.wmv,.m4v,.png,.jpg,.jpeg,.webp" hidden @change="onVideo" />
            <span class="u-badge" :class="form.videoUrl ? 'ok' : ''">{{ form.videoUrl ? '已导入' : '未选择' }}</span>
          </div>
          <div v-if="form.videoUrl" class="av-import-preview">
            <MediaPlayer :src="form.videoUrl" />
          </div>
        </div>
        <div class="u-modal-f"><button class="btn" @click="importOpen = false">取消</button><button class="btn primary" data-guide="human-save" @click="saveAvatar">保存数字人</button></div>
      </div>
    </div>

    <!-- 重命名 -->
    <div v-if="editOpen" class="u-mask" @click.self="editOpen = false">
      <div class="u-modal">
        <div class="u-modal-h"><h3>重命名</h3><button @click="editOpen = false">×</button></div>
        <div class="u-modal-b"><div class="u-field"><label>数字人名称</label><input v-model="edit.name" class="u-inp" type="text" /></div></div>
        <div class="u-modal-f"><button class="btn" @click="editOpen = false">取消</button><button class="btn primary" @click="doRename">确认</button></div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.avatars{display:flex;flex-direction:column;gap:16px;max-width:1400px;width:100%}
.eyebrow{display:block;font-size:10.5px;letter-spacing:.22em;color:var(--ink3);font-family:var(--num);margin-bottom:8px}
.pg-head{display:flex;align-items:flex-end;gap:20px;flex-wrap:wrap}
.pg-head h1{margin:0;font-size:30px;line-height:1.25}
.lede{margin:8px 0 0;color:var(--ink2);font-size:12.5px;line-height:1.8}
.pg-acts{display:flex;gap:9px;align-items:center}
.spacer{flex:1}
.empty{padding:56px 0;text-align:center;color:var(--ink3);font-size:13px;border:1px dashed var(--rule2);border-radius:var(--radius)}

.av-layout{display:grid;grid-template-columns:minmax(0,1fr) 300px;gap:16px;align-items:start}
.av-main,.av-list{background:var(--sheet);border:1px solid var(--rule);border-radius:var(--radius);overflow:hidden}
.av-cap{display:flex;align-items:center;gap:10px;padding:12px 16px;border-bottom:1px solid var(--rule)}
.own-bar{width:12px;height:2px;background:var(--seal);flex:none}
.av-cap b{font-family:var(--serif);font-size:14px;font-weight:600}
.av-cap-n{font-family:var(--num);font-size:11px;color:var(--ink3);letter-spacing:.06em}

/* 主舞台：限制高度，取景框居中 */
.av-stage{height:430px;background:var(--stage);display:flex;align-items:stretch;justify-content:center}
.av-stage :deep(.mp){flex:1;border:0;border-radius:0}
.av-novideo{display:flex;align-items:center;justify-content:center;color:var(--stage-tx);opacity:.65;font-size:12.5px}
.av-info{padding:14px 18px;display:grid;grid-template-columns:1fr 1fr;gap:8px 22px;border-top:1px solid var(--rule)}
.av-info-row{display:flex;flex-direction:column;gap:1px}
.av-info-row span{font-size:10.5px;color:var(--ink3);letter-spacing:.06em}
.av-info-row b{font-size:12.5px;font-weight:600;color:var(--tx)}
.av-info-row b.ok{color:var(--ok)}
.av-info-row b.bad{color:var(--bad)}
.av-info-ops{grid-column:1/-1;display:flex;gap:8px;margin-top:6px;padding-top:10px;border-top:1px solid var(--rule)}

/* 片段条 */
.av-segs{display:flex;flex-direction:column;gap:10px;padding:12px}
.av-seg{display:grid;grid-template-columns:62px 1fr;gap:11px;padding:8px;border:1px solid var(--rule);
  border-radius:var(--radius);cursor:pointer;position:relative;transition:.18s ease;background:transparent}
.av-seg:hover{border-color:var(--rule2);background:var(--panel2)}
.av-seg.on{border-color:var(--seal);box-shadow:inset 0 0 0 1px var(--seal)}
.av-seg-shot{position:relative;aspect-ratio:9/16;background:var(--stage);border-radius:2px;overflow:hidden}
.av-seg-shot video{width:100%;height:100%;object-fit:contain;display:block}
.av-seg-ph{width:100%;height:100%;display:flex;align-items:center;justify-content:center;font-size:22px}
.av-seg-num{position:absolute;left:4px;top:4px;font-family:var(--num);font-size:10px;color:#F2EEE5;
  background:rgba(20,19,17,.75);padding:1px 5px;border-radius:1px}
.av-seg-play{position:absolute;right:4px;bottom:4px;width:21px;height:21px;border-radius:50%;
  display:flex;align-items:center;justify-content:center;background:rgba(242,238,229,.92);color:#141311}
.av-seg-play:hover{background:var(--solid);color:var(--solid-tx)}
.av-seg-meta{min-width:0;padding-top:3px}
.av-seg-name{font-size:12.5px;color:var(--tx);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.av-seg-sub{margin-top:3px;font-size:10.5px;color:var(--ink3)}
.av-seg-ops{grid-column:2;display:flex;gap:8px;margin-top:4px}
.av-seg-ops button{font-size:11px;color:var(--ink3);padding:0}
.av-seg-ops button:hover{color:var(--seal)}
.av-tip{margin:0;padding:0 16px 14px;font-size:10.5px;line-height:1.7;color:var(--ink3)}
.av-import-preview{height:250px;margin-top:12px;border-radius:var(--radius);overflow:hidden}
.av-upload-guide{margin:6px 0 10px;color:var(--ink2);font-size:12px;line-height:1.7}
.av-import-preview :deep(.mp){height:100%}
@media (max-width:900px){.av-layout{grid-template-columns:1fr}.av-stage{height:380px}.av-segs{display:grid;grid-template-columns:repeat(3,1fr)}.av-seg{grid-template-columns:1fr}.av-seg-shot{aspect-ratio:9/16}.av-seg-ops{grid-column:1}}
@media (max-width:620px){.pg-head h1{font-size:26px}.av-stage{height:320px}.av-info{grid-template-columns:1fr}.av-segs{grid-template-columns:repeat(2,1fr)}}
</style>
