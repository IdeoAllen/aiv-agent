<script setup lang="ts">
/** 声音管理 · 上传一段样本 → 命名 → 添加音色，一路到底（独立设计，ADR-0019）。
 *
 *  这里以前有一个「云端复刻音色」页签：点「开始复刻」只是空等 900ms 然后
 *  提示「复刻成功」，既没有真的调复刻、也把样本原音当成复刻结果入库
 *  （用户点了没反应 / 听到的还是原音）。本次按「不造假」口径删除该页签：
 *  真正的复刻由后端在生成配音时用百炼 voice-enrollment 按样本现场完成
 *  （见 adapters/cloud/tts.py），界面上只保留「上传 + 命名 + 添加」与试听。 */
import { computed, ref } from 'vue';
import { useMedia } from '../stores/media';
import { useSession } from '../stores/session';

const m = useMedia();
const s = useSession();
const player = ref<HTMLAudioElement | null>(null);
const fileInput = ref<HTMLInputElement | null>(null);
/** 本地声音样本：所选上传音频 URL + 参考转写稿（ref_text，可选）。 */
const localForm = ref({ name: '', refText: '', url: '' });
const renameOpen = ref(false);
const renameId = ref('');
const renameName = ref('');

/** 一个列表管所有音色：内置 / 上传 / 复刻都在这里，不再分页签。 */
const allVoices = computed(() => m.state.voices || []);
const defaults = computed(() => m.of('voices'));
const samples = computed(() => m.of('voice_samples'));
/** 内置音色（sys: 前缀）只能试听，不能改名或删除。 */
function isBuiltin(v: any): boolean { return String(v?.id || '').startsWith('sys:'); }

/**
 * 试听：优先随包样本；没有样本的音色由后端按所属渠道现场合成（缓存复用）。
 * 一律先 fetch 再喂给 audio，失败能拿到后端原因，不再出现「点了没声音」。
 */
async function listen(v: any) {
  if (!v?.url && !v?.id) { s.say('当前音色暂无可播放音频'); return; }
  const preview = `/api/media/voice-preview/${encodeURIComponent(v?.id || '')}`;
  // 随包样本可能已被清理：先试样本，失败了再让后端现场合成/本机兜底，
  // 不在界面上甩出「not found」这种后端术语。
  const urls = v?.url ? [v.url, preview] : [preview];
  let tok = '';
  try { tok = localStorage.getItem('aiv-token') || ''; } catch { /* ignore */ }
  let lastErr = '';
  for (const url of urls) {
    try {
      const res = await fetch(url, { headers: tok ? { Authorization: `Bearer ${tok}` } : {} });
      if (!res.ok) {
        let detail = '';
        try { detail = String((await res.json())?.detail || ''); } catch { /* ignore */ }
        // 旧后台还没有这个接口：新界面配了旧进程，提示重启而不是让用户以为音色坏了
        lastErr = detail.includes('接口不存在')
          ? '程序版本较旧，请关闭窗口重新打开'
          : (res.status === 404 ? '样本缺失' : `试听失败（${res.status}）`);
        continue;
      }
      if (!player.value) { s.say('播放器未就绪，请刷新页面'); return; }
      player.value.src = URL.createObjectURL(await res.blob());
      void player.value.play().catch(() => s.say('浏览器阻止了播放，请再点一次试听', 'error'));
      return;
    } catch {
      lastErr = '本地服务未连接';
    }
  }
  s.say(`${v?.name || '该音色'}暂时听不了（${lastErr || '未知原因'}），请换一个音色试试`, 'error');
}

async function playSample() {
  const v = defaults.value.find((x: any) => x.url) || defaults.value[0] || samples.value[0];
  if (!v) { s.say('暂无可播放样本'); return; }
  await listen(v);
}
async function onLocal(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0];
  if (!file) return;
  if (!/\.(wav|mp3|m4a|aac|flac|ogg)$/i.test(file.name)) { s.say('仅支持 wav / mp3 / m4a 等音频文件'); return; }
  const it = await m.importFile(file);
  localForm.value.url = it.url;
  if (!localForm.value.name) localForm.value.name = file.name.replace(/\.[^.]+$/, '');
  s.say('已选择声音样本，点「添加音色」即可保存');
}
async function addLocal() {
  if (!localForm.value.url) { s.say('请先上传一段声音'); return; }
  if (!localForm.value.name.trim()) { s.say('请填写音色名称'); return; }
  await m.addVoice(localForm.value.name.trim(), {
    url: localForm.value.url, source: '本地声音', kind: '本地声音样本',
    ref_text: localForm.value.refText.trim(),
  });
  localForm.value = { name: '', refText: '', url: '' };
  s.say('音色已添加，生成配音时会按这段样本复刻');
}
function openRename(v: any) { renameId.value = v.id; renameName.value = v.name; renameOpen.value = true; }
async function doRename() {
  const v = (m.state.voices || []).find(x => x.id === renameId.value);
  if (v) { v.name = renameName.value; await m.save(); s.say('重命名成功'); }
  renameOpen.value = false;
}
async function del(v: any) { await m.delVoice(v.id); s.say('删除成功'); }
async function refresh() { await m.reload(); s.say('音色列表已刷新'); }
</script>

<template>
  <div class="u-col">
    <div class="card u-card">
      <div class="u-h"><span class="bar" /><h2>我的声音</h2>
        <span class="state">{{ allVoices.length }} 个音色</span>
        <button class="act" @click="refresh">刷新</button></div>

      <!-- 一条路径：上传样本 → 命名 → 添加音色。真正的复刻在生成配音时按样本完成。 -->
      <p class="u-mini" style="margin:0 0 10px">上传一段自己的录音（10 秒以上最准）→ 命名 → 添加音色，生成配音时按样本复刻。</p>
      <!-- 引导锚点只框「命名 + 参考文案」这一行，不框整张卡（否则高亮框比目标大很多） -->
      <div class="u-row2" data-guide="voice-form">
        <div class="u-field"><label>音色名称</label><input v-model="localForm.name" class="u-inp" type="text" placeholder="请输入音色名称" /></div>
        <div class="u-field"><label>参考文案（可选）</label><input v-model="localForm.refText" class="u-inp" type="text" placeholder="参考音频里念过的原话，提升克隆相似度" /></div>
      </div>
      <div class="u-btns" style="margin-bottom:12px">
        <button class="btn primary sm" data-guide="voice-upload" @click="fileInput?.click()">
          {{ localForm.url ? '重新上传样本' : '上传声音' }}
        </button>
        <input ref="fileInput" type="file" accept=".wav,.mp3,.m4a,.aac,.flac,.ogg" hidden @change="onLocal" />
        <button class="btn sm" data-guide="voice-save" :disabled="!localForm.url" @click="addLocal">添加音色</button>
        <button class="btn ghost sm" @click="playSample">播放样本</button>
        <span v-if="localForm.url" class="u-badge ok">已选择样本</span>
      </div>

      <div class="u-tablewrap">
      <table class="u-table">
        <thead><tr><th>声音名称</th><th>来源</th><th>类型</th><th style="width:220px">操作</th></tr></thead>
        <tbody>
          <tr v-for="v in allVoices" :key="v.id">
            <td>{{ v.name }}</td>
            <td>{{ v.source || (isBuiltin(v) ? '声音库' : '本地声音') }}</td>
            <td>{{ v.kind || '默认音色' }}</td>
            <td>
              <button class="btn sm" @click="listen(v)">{{ isBuiltin(v) ? '在线试听' : '试听克隆' }}</button>
              <template v-if="!isBuiltin(v)">
                <button class="btn ghost sm" @click="openRename(v)">编辑</button>
                <button class="btn ghost sm" @click="del(v)">删除</button>
              </template>
            </td>
          </tr>
          <tr v-if="!allVoices.length"><td colspan="4" class="u-mini">暂无音色</td></tr>
        </tbody>
      </table>
      </div>
      <audio ref="player" class="u-audio" controls preload="none" />
    </div>
  </div>

  <div v-if="renameOpen" class="u-mask" @click.self="renameOpen = false">
    <div class="u-modal">
      <div class="u-modal-h"><h3>编辑音色名称</h3><button @click="renameOpen = false">×</button></div>
      <div class="u-modal-b"><div class="u-field"><label>声音名称</label><input v-model="renameName" class="u-inp" type="text" /></div></div>
      <div class="u-modal-f"><button class="btn" @click="renameOpen = false">取消</button><button class="btn primary" @click="doRename">确认</button></div>
    </div>
  </div>
</template>
