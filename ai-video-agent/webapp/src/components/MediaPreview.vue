<script setup lang="ts">
/**
 * 专业媒体预览弹窗 · 留白叙事 v1.2
 * 左：影院播放舞台（复用 MediaPlayer）；右：文件信息面板（含授权状态）。
 * 取代原来「黑块 + 原生 controls」的粗放预览，统一素材页 / 形象页 / 成片预览口径。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import MediaPlayer from './MediaPlayer.vue';

const props = defineProps<{ asset: any; title?: string }>();
const emit = defineEmits<{ (e: 'close'): void }>();

const IMG = ['png', 'jpg', 'jpeg', 'webp', 'gif', 'ico'];
const VID = ['mp4', 'mov', 'mkv', 'avi'];
const AUD = ['mp3', 'wav', 'm4a'];
const ext = computed(() => String(props.asset?.ext || '').toLowerCase());
const isImg = computed(() => IMG.includes(ext.value));
const isVid = computed(() => VID.includes(ext.value));
const isAud = computed(() => AUD.includes(ext.value));
const kindText = computed(() => isVid.value ? '视频' : isImg.value ? '图片' : isAud.value ? '音频' : '文件');
const url = computed(() => props.asset?.url || '');
const name = computed(() => props.asset?.name || props.title || '未命名');
const sizeText = computed(() => {
  const n = Number(props.asset?.size || 0);
  return n > 1024 * 1024 ? (n / 1024 / 1024).toFixed(2) + ' MB' : (n / 1024).toFixed(0) + ' KB';
});
const realPortrait = ref<boolean | null>(null);
function onPortrait(v: boolean) { realPortrait.value = v; }
const portrait = computed(() => realPortrait.value ?? props.asset?.orientation === 'portrait');
const orientText = computed(() => realPortrait.value === null
  ? (props.asset?.orientation === 'portrait' ? '竖屏 9:16' : '横屏 16:9（待检测）')
  : (realPortrait.value ? '竖屏 9:16' : '横屏 16:9'));
const licenseText = computed(() => {
  const l = props.asset?.license;
  if (l === 'self-owned') return '自有素材 · 可随包';
  if (l === 'free-commercial') return '免费可商用 · 可随包';
  if (l === 'unverified') return '授权未核实 · 不随包';
  return '未标注 · 开发素材库';
});
const licenseClass = computed(() => props.asset?.license === 'unverified' ? 'bad' : 'ok');
function close() { emit('close'); }
function onKey(e: KeyboardEvent) { if (e.key === 'Escape') close(); }
onMounted(() => document.addEventListener('keydown', onKey));
onBeforeUnmount(() => document.removeEventListener('keydown', onKey));
</script>

<template>
  <div class="pv-mask" @click.self="close">
    <div class="pv" role="dialog" aria-modal="true">
      <header class="pv-h">
        <span class="pv-kind">{{ kindText }}</span>
        <h3>{{ name }}</h3>
        <button class="pv-x" @click="close" aria-label="关闭">×</button>
      </header>

      <div class="pv-b">
        <div class="pv-stage">
          <MediaPlayer v-if="isVid" :src="url" :poster="asset.cover || undefined"
                       :device="portrait" :label="name" @portrait="onPortrait" />
          <MediaPlayer v-else-if="isAud" kind="audio" :src="url" :label="name" />
          <img v-else-if="isImg" :src="url" :alt="name" />
          <div v-else class="pv-file">
            <span class="pv-file-ext">{{ ext.toUpperCase() }}</span>
            <span>{{ sizeText }}</span>
          </div>
        </div>

        <aside class="pv-meta">
          <div class="pv-cap">文件信息 <span class="pv-cap-line" /></div>
          <dl>
            <div><dt>名称</dt><dd :title="name">{{ name }}</dd></div>
            <div><dt>格式</dt><dd>{{ ext.toUpperCase() }}</dd></div>
            <div><dt>大小</dt><dd>{{ sizeText }}</dd></div>
            <div><dt>方向</dt><dd>{{ orientText }}</dd></div>
            <div><dt>授权</dt><dd><span class="pv-lic" :class="licenseClass">{{ licenseText }}</span></dd></div>
            <div v-if="asset.rel"><dt>路径</dt><dd class="pv-path" :title="asset.rel">{{ asset.rel }}</dd></div>
          </dl>
          <div class="pv-note">
            <i />素材仅在本机读取。标注为「不随包」的项目不会进入发布包。
          </div>
        </aside>
      </div>

      <footer class="pv-f">
        <span class="pv-hint">空格播放 / 暂停 · ← → 快退快进 · f 全屏 · Esc 关闭</span>
        <span class="spacer" />
        <a v-if="url" class="btn sm" :href="url" :download="name">下载原件</a>
        <button class="btn primary sm" @click="close">关闭</button>
      </footer>
    </div>
  </div>
</template>

<style scoped>
.pv-mask{position:fixed;inset:0;background:rgba(10,9,8,.72);backdrop-filter:blur(3px);
  display:flex;align-items:center;justify-content:center;z-index:120;padding:24px;animation:pv-in .18s ease both}
@keyframes pv-in{from{opacity:0}to{opacity:1}}
.pv{width:min(1060px,100%);max-height:88vh;display:flex;flex-direction:column;
  background:var(--sheet);border:1px solid var(--shell-line);border-radius:6px;
  box-shadow:0 24px 70px rgba(0,0,0,.45);overflow:hidden;animation:pv-rise .2s ease both}
@keyframes pv-rise{from{opacity:0;transform:translateY(10px)}to{opacity:1;transform:translateY(0)}}
.pv-h{flex:none;display:flex;align-items:center;gap:12px;padding:14px 20px;border-bottom:1px solid var(--rule)}
.pv-kind{flex:none;font-size:10.5px;letter-spacing:.1em;padding:2px 9px;
  border:1px solid var(--seal-line);color:var(--seal);border-radius:1px}
.pv-h h3{margin:0;font-size:15.5px;font-weight:600;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pv-x{margin-left:auto;font-size:22px;line-height:1;color:var(--ink3);padding:0 4px}
.pv-x:hover{color:var(--seal)}

.pv-b{flex:1;min-height:0;display:grid;grid-template-columns:1fr 248px}
.pv-stage{min-width:0;min-height:340px;background:var(--stage);display:flex;align-items:stretch;justify-content:center;padding:0}
.pv-stage :deep(.mp){flex:1;border:0;border-radius:0}
.pv-stage>img{width:100%;height:100%;max-height:66vh;object-fit:contain;display:block}
.pv-file{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:10px;color:var(--stage-tx);opacity:.8}
.pv-file-ext{font-family:var(--num);font-size:34px;letter-spacing:.1em}

.pv-meta{border-left:1px solid var(--rule);padding:18px 18px;display:flex;flex-direction:column;gap:14px;overflow:auto;background:var(--sheet)}
.pv-cap{display:flex;align-items:center;gap:10px;font-family:var(--serif);font-size:13.5px;font-weight:600}
.pv-cap-line{flex:1;height:1px;background:var(--rule)}
.pv-meta dl{margin:0;display:flex;flex-direction:column;gap:11px}
.pv-meta dl>div{display:flex;flex-direction:column;gap:2px}
.pv-meta dt{font-size:10.5px;color:var(--ink3);letter-spacing:.08em}
.pv-meta dd{margin:0;font-size:12.5px;color:var(--tx);word-break:break-all;line-height:1.6}
.pv-path{font-family:var(--num);font-size:11.5px;color:var(--ink2)}
.pv-lic{display:inline-block;padding:2px 8px;border-radius:1px;font-size:11px;border:1px solid}
.pv-lic.ok{color:var(--ok);border-color:var(--st-ok-ln);background:var(--st-ok-bg)}
.pv-lic.bad{color:var(--warn);border-color:var(--st-warn-ln);background:var(--st-warn-bg)}
.pv-note{margin-top:auto;padding:10px 12px;background:var(--panel2);border-left:2px solid var(--rule2);
  font-size:11px;line-height:1.75;color:var(--ink3);display:flex;gap:8px}
.pv-note i{flex:none;width:5px;height:5px;margin-top:7px;border-radius:50%;background:var(--rule2)}

.pv-f{flex:none;display:flex;align-items:center;gap:10px;padding:12px 20px;border-top:1px solid var(--rule)}
.pv-hint{font-size:10.5px;color:var(--ink3)}
.spacer{flex:1}
@media (max-width:820px){
  .pv-b{grid-template-columns:1fr}
  .pv-meta{border-left:0;border-top:1px solid var(--rule)}
  .pv-stage{min-height:260px}
  .pv-hint{display:none}
}
</style>
