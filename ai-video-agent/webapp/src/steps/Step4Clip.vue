<script setup lang="ts">
/** ④ 成片 · 视频剪辑 + 封面制作（一次一事 · 渐进披露）
 *  页面只留关键动作；字幕/标题/封面共用一套 style，全部高级参数收进一个弹层。
 *  能力不减（模板、字体、字幕、画中画、BGM、封面都在），但不堆砌、客户无压力。 */
import { computed, ref } from 'vue';
import { ANIMS, TITLE_KINDS, useFlow } from '../stores/flow';
import { WORD_RUNNING, WORD_PROGRESS, WORD_DONE } from '../api/m40';
import { useMedia } from '../stores/media';
import MediaPlayer from '../components/MediaPlayer.vue';

const f = useFlow();
const m = useMedia();
const videoInput = ref<HTMLInputElement | null>(null);
const bgInput = ref<HTMLInputElement | null>(null);
const coverInput = ref<HTMLInputElement | null>(null);
const pipInput = ref<HTMLInputElement | null>(null);

const fonts = computed(() => m.of('fonts'));
const bgms = computed(() => m.of('bgm'));
const pips = computed(() => m.of('pip'));
const templates = computed(() => m.state.templates || []);
const coverTemplates = computed(() => m.of('cover_templates'));
const covers = computed(() => m.of('covers'));
const activeTemplate = computed(() => templates.value.find(t => t.id === f.clip.template));

function setTab(t: '模板剪辑' | '自定义剪辑') { f.clip.tab = t; f.persist(); }
function pickFont(name: string) { f.applyFont(name); f.persist(); }
function pickBgm(url: string) {
  f.clip.bgmUrl = url;
  f.clip.bgmName = bgms.value.find(b => b.url === url)?.name || '';
  f.persist();
}
async function onVideo(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0];
  if (!file) return;
  if (!/\.(mp4|mov|mkv|avi)$/i.test(file.name)) { f.say('请上传视频文件，支持 mp4 / mov / mkv'); return; }
  const it = await m.importFile(file);
  f.clip.videoUrl = it.url; f.clip.videoFile = it.name; f.say('视频已选择'); f.persist();
}
async function upload(e: Event, kind: 'bg' | 'cover' | 'pip') {
  const file = (e.target as HTMLInputElement).files?.[0];
  if (!file) return;
  if (kind === 'bg' && !/\.(jpg|jpeg|png)$/i.test(file.name)) { f.say('仅支持 JPG / PNG 格式的图片'); return; }
  if (kind === 'bg' && file.size > 5 * 1024 * 1024) { f.say('图片大小不能超过 5MB'); return; }
  const it = await m.importFile(file);
  if (kind === 'bg') { f.cover.customBg = it.url; f.cover.bgSource = '自定义'; f.say('自定义背景已选择'); }
  else if (kind === 'cover') { f.cover.url = it.url; f.cover.generated = true; f.say('封面已选择'); }
  else { f.clip.pipUrl = it.url; f.clip.pipName = it.name; f.pipPickerOpen = false; f.say('素材添加成功'); }
  f.persist();
}
function pickPip(a: any) {
  f.clip.pipUrl = a.url; f.clip.pipName = a.name;
  f.pipPickerOpen = false; f.say('素材添加成功'); f.persist();
}
function genTitle() {
  f.cover.title1 = f.titles[0] || f.cover.title1;
  f.cover.title2 = f.titles[1] || f.cover.title2;
  f.say('标题生成成功'); f.persist();
}
function isVideo(url: string) { return /\.(mp4|mov|mkv|webm)$/i.test(url); }
function delTemplate(id: string) { void m.delTemplate(id).catch(() => f.say('系统模板不能删除')); }
</script>

<template>
  <div class="u-grid2">
    <!-- 视频剪辑：常驻只有模板、素材与关键动作 -->
    <div class="u-col">
      <section class="card u-card">
        <div class="u-h"><span class="bar" /><h2>视频剪辑</h2>
          <span class="state" :class="f.clip.clipping ? 'run' : ''">{{ f.clip.clipping ? WORD_RUNNING : (f.clip.percent >= 100 ? WORD_DONE : '待剪辑') }}</span></div>
        <div class="u-tabs">
          <button :class="{ on: f.clip.tab === '模板剪辑' }" @click="setTab('模板剪辑')">模板剪辑</button>
          <button :class="{ on: f.clip.tab === '自定义剪辑' }" @click="setTab('自定义剪辑')">自定义剪辑</button>
        </div>

        <div class="u-sec">剪辑模板 <span class="mini">{{ activeTemplate?.name || '未选择模板' }}</span></div>
        <div class="u-thumbs c3" style="margin-bottom:10px">
          <div v-for="t in templates" :key="t.id" class="u-thumb" :class="{ on: f.clip.template === t.id }" @click="f.clip.template = t.id; f.persist()">
            <div class="ph">{{ t.preset ? '▣' : '★' }}</div>
            <div class="cap">{{ t.name }}</div>
            <span v-if="!t.preset" class="del" @click.stop="delTemplate(t.id)">×</span>
          </div>
        </div>
        <div class="u-btns" style="margin-bottom:12px">
          <button class="btn sm" @click="f.templateSaveOpen = true">保存模板</button>
          <button class="btn sm" @click="videoInput?.click()">点击上传视频</button>
          <input ref="videoInput" type="file" accept=".mp4,.mov,.mkv,.avi" hidden @change="onVideo" />
          <button class="btn ghost sm" @click="f.clip.previewOpen = true">预览成片</button>
        </div>

        <div class="u-row3" style="margin-bottom:6px">
          <div class="u-field"><label>视频质量</label><select v-model="f.clip.quality" class="u-inp" @change="f.persist()"><option>低档</option><option>中档</option><option>高档</option></select></div>
          <div class="u-field"><label>剪辑方式</label><select v-model="f.clip.mode" class="u-inp" @change="f.persist()"><option>普通剪辑</option><option>快速剪辑</option></select></div>
          <div class="u-field"><label>字幕动效</label><select v-model="f.style.anim" class="u-inp" @change="f.persist()"><option v-for="a in ANIMS" :key="a">{{ a }}</option></select></div>
        </div>
        <div style="font-size:11px;opacity:.6;line-height:1.6;margin:0 0 12px">
          参与出片：视频质量、字幕、字幕样式、背景音乐与音量、封面两行标题；
          剪辑方式、字幕动效、顶部标题、画中画、模板剪辑、上传视频、封面模板与背景均真实进入成片。
        </div>

        <div class="u-sec">合成内容</div>
        <div class="u-row tight" style="margin-bottom:10px">
          <label class="u-check"><input v-model="f.clip.showTitle" type="checkbox" @change="f.persist()" />顶部标题</label>
          <label class="u-check"><input v-model="f.subtitleOn" type="checkbox" @change="f.persist()" />字幕</label>
          <label class="u-check"><input v-model="f.clip.bgmOn" type="checkbox" @change="f.persist()" />背景音乐</label>
        </div>
        <div class="u-btns" style="margin-bottom:10px">
          <button class="btn sm" @click="f.pipPickerOpen = true">素材库选择画中画</button>
          <button class="btn sm" @click="pipInput?.click()">从此电脑</button>
          <input ref="pipInput" type="file" accept="image/*,video/*" hidden @change="upload($event, 'pip')" />
          <button class="btn ghost sm" @click="f.clip.pipUrl = ''; f.clip.pipName = ''; f.persist()">清除</button>
          <span class="u-badge" :class="f.clip.pipUrl ? 'ok' : ''">{{ f.clip.pipUrl ? '已加画中画' : '未添加' }}</span>
        </div>

        <div class="u-btns">
          <button class="btn primary" :disabled="f.busy" @click="f.startClip()">开始剪辑</button>
          <button class="btn" @click="f.clip.advancedOpen = true">高级设置</button>
          <button class="btn ghost" @click="f.cancelRun()">取消剪辑</button>
        </div>
        <div class="u-progress" v-if="f.clip.clipping || f.clip.percent > 0"><i :style="{ width: f.clip.percent + '%' }" /></div>
        <div v-if="f.clip.clipping" class="u-meta"><span>{{ WORD_PROGRESS }}</span><span>{{ f.clip.percent }}%</span></div>
      </section>
    </div>

    <!-- 封面制作：常驻只有模板、背景、两行标题与生成 -->
    <div class="u-col">
      <section class="card u-card">
        <div class="u-h"><span class="bar" /><h2>封面制作</h2>
          <span class="state" :class="f.cover.generated ? 'ok' : ''">{{ f.cover.generated ? '封面生成成功' : '待生成' }}</span></div>

        <div class="u-sec">模板选择 <span class="mini">{{ coverTemplates.length }} 套</span></div>
        <div class="u-thumbs" style="margin-bottom:12px">
          <div v-for="t in coverTemplates" :key="t.id" class="u-thumb" :class="{ on: f.cover.template === t.url }" @click="f.cover.template = t.url; f.persist()">
            <img :src="t.url" :alt="t.name" />
            <div class="cap">{{ t.name }}</div>
          </div>
        </div>

        <div class="u-tabs">
          <button :class="{ on: f.cover.bgSource === '形象封面' }" @click="f.cover.bgSource = '形象封面'; f.persist()">形象封面</button>
          <button :class="{ on: f.cover.bgSource === '自定义' }" @click="f.cover.bgSource = '自定义'; f.persist()">自定义背景</button>
        </div>
        <div class="u-btns" style="margin-bottom:12px">
          <button class="btn sm" @click="bgInput?.click()">{{ f.cover.customBg ? '重新选择图片' : '选择图片' }}</button>
          <input ref="bgInput" type="file" accept=".jpg,.jpeg,.png" hidden @change="upload($event, 'bg')" />
          <button class="btn ghost sm" @click="coverInput?.click()">点击上传封面</button>
          <input ref="coverInput" type="file" accept=".jpg,.jpeg,.png" hidden @change="upload($event, 'cover')" />
        </div>

        <div class="u-row2">
          <div class="u-field"><label>第一行</label><input v-model="f.cover.title1" class="u-inp" type="text" :placeholder="f.titles[0] || '留空自动取第①条标题'" @change="f.persist()" /></div>
          <div class="u-field"><label>第二行</label><input v-model="f.cover.title2" class="u-inp" type="text" :placeholder="f.titles[1] || '留空自动取第②条标题'" @change="f.persist()" /></div>
        </div>
        <div class="u-btns" style="margin-bottom:12px">
          <button class="btn sm" @click="genTitle">生成标题</button>
          <select v-model="f.titleKind" class="u-inp" style="width:130px;flex:none" @change="f.persist()">
            <option v-for="k in TITLE_KINDS" :key="k">{{ k }}</option>
          </select>
        </div>

        <div class="u-sec">封面预览</div>
        <div class="u-preview" style="min-height:180px">
          <img :src="f.cover.url || f.cover.customBg || f.cover.template || covers[0]?.url || ''" alt="封面预览" />
          <div class="overlay" :style="{ fontFamily: f.style.font || 'inherit', fontSize: Math.min(f.style.size, 34) + 'px', color: f.style.color, textShadow: `0 0 ${f.style.outlineW}px ${f.style.outline}, ${f.style.shadowX}px ${f.style.shadowY}px 3px ${f.style.shadow}` }">
            {{ f.cover.title1 }}<template v-if="f.cover.title2">&#10;{{ f.cover.title2 }}</template>
          </div>
        </div>
        <div class="u-btns" style="margin-top:12px">
          <button class="btn primary" :disabled="f.busy" @click="f.genCover()">生成封面</button>
          <button class="btn" @click="f.clip.advancedOpen = true">文字样式</button>
        </div>
      </section>
    </div>
  </div>

  <!-- 唯一的高级设置弹层：一份 style 驱动字幕 / 顶部标题 / 封面 -->
  <div v-if="f.clip.advancedOpen" class="u-mask" @click.self="f.clip.advancedOpen = false">
    <div class="u-modal wide">
      <div class="u-modal-h"><h3>高级设置</h3><button @click="f.clip.advancedOpen = false">×</button></div>
      <div class="u-modal-b">
        <div class="u-sec">文字样式</div>
        <div class="u-row3">
          <div class="u-kv"><label>字体文件</label><select v-model="f.style.font" class="u-inp" @change="pickFont(f.style.font)"><option value="">系统默认</option><option v-for="x in fonts" :key="x.id" :value="x.name">{{ x.name }}</option></select></div>
          <div class="u-kv"><label>字体大小</label><input v-model.number="f.style.size" class="u-inp" type="number" min="12" @change="f.persist()" /></div>
          <div class="u-kv"><label>对齐方式</label><select v-model="f.style.align" class="u-inp" @change="f.persist()"><option>左对齐</option><option>居中</option><option>右对齐</option></select></div>
        </div>
        <div class="u-row4">
          <div class="u-kv"><label>文字颜色</label><input v-model="f.style.color" class="u-color" type="color" @change="f.persist()" /></div>
          <div class="u-kv"><label>描边颜色</label><input v-model="f.style.outline" class="u-color" type="color" @change="f.persist()" /></div>
          <div class="u-kv"><label>阴影颜色</label><input v-model="f.style.shadow" class="u-color" type="color" @change="f.persist()" /></div>
          <div class="u-kv"><label>描边宽度</label><input v-model.number="f.style.outlineW" class="u-inp" type="number" min="0" @change="f.persist()" /></div>
        </div>
        <div class="u-row4">
          <div class="u-kv"><label>阴影X偏移</label><input v-model.number="f.style.shadowX" class="u-inp" type="number" @change="f.persist()" /></div>
          <div class="u-kv"><label>阴影Y偏移</label><input v-model.number="f.style.shadowY" class="u-inp" type="number" @change="f.persist()" /></div>
          <div class="u-kv"><label>字幕左右边距</label><input v-model.number="f.style.margin" class="u-inp" type="number" min="0" @change="f.persist()" /></div>
          <div class="u-kv"><label>字幕动效</label><select v-model="f.style.anim" class="u-inp" @change="f.persist()"><option v-for="a in ANIMS" :key="a">{{ a }}</option></select></div>
        </div>

        <div class="u-sec" style="margin-top:14px">顶部标题</div>
        <div class="u-row2">
          <div class="u-kv"><label>标题第一行</label><input v-model="f.clip.title1" class="u-inp" type="text" @change="f.persist()" /></div>
          <div class="u-kv"><label>标题第二行</label><input v-model="f.clip.title2" class="u-inp" type="text" @change="f.persist()" /></div>
        </div>
        <div class="u-row4">
          <div class="u-kv"><label>开始时间(秒)</label><input v-model.number="f.clip.titleStart" class="u-inp" type="number" min="0" @change="f.persist()" /></div>
          <div class="u-kv"><label>显示时长(秒)</label><input v-model.number="f.clip.titleDuration" class="u-inp" type="number" min="0" @change="f.persist()" /></div>
          <div class="u-kv"><label>位置方式</label><label class="u-check"><input v-model="f.clip.titleCenter" type="checkbox" @change="f.persist()" />居中</label></div>
        </div>

        <div class="u-sec" style="margin-top:14px">画中画与背景音乐</div>
        <div class="u-row4">
          <div class="u-kv"><label>位置 X</label><input v-model.number="f.clip.pipX" class="u-inp" type="number" @change="f.persist()" /></div>
          <div class="u-kv"><label>位置 Y</label><input v-model.number="f.clip.pipY" class="u-inp" type="number" @change="f.persist()" /></div>
          <div class="u-kv"><label>尺寸 W</label><input v-model.number="f.clip.pipW" class="u-inp" type="number" @change="f.persist()" /></div>
          <div class="u-kv"><label>尺寸 H</label><input v-model.number="f.clip.pipH" class="u-inp" type="number" @change="f.persist()" /></div>
        </div>
        <div class="u-kv"><label>选择背景音乐</label>
          <select class="u-inp" :value="f.clip.bgmUrl" @change="pickBgm(($event.target as HTMLSelectElement).value)">
            <option value="">请选择</option>
            <option v-for="b in bgms" :key="b.id" :value="b.url">{{ b.name }}（{{ (b.size / 1024 / 1024).toFixed(1) }}MB）</option>
          </select></div>
        <div class="u-kv"><label>背景音量</label><input v-model.number="f.clip.bgmVol" class="u-range" type="range" min="0" max="100" @change="f.persist()" /><span class="val">{{ f.clip.bgmVol }}%</span></div>
        <div class="u-kv"><label>人声音量</label><input v-model.number="f.clip.voiceVol" class="u-range" type="range" min="0" max="100" @change="f.persist()" /><span class="val">{{ f.clip.voiceVol }}%</span></div>
      </div>
      <div class="u-modal-f"><button class="btn" @click="f.clip.advancedOpen = false; f.persist()">完成</button></div>
    </div>
  </div>

  <!-- 保存模板 -->
  <div v-if="f.templateSaveOpen" class="u-mask" @click.self="f.templateSaveOpen = false">
    <div class="u-modal">
      <div class="u-modal-h"><h3>保存模板</h3><button @click="f.templateSaveOpen = false">×</button></div>
      <div class="u-modal-b"><div class="u-field"><label>请输入模板名称</label><input v-model="f.templateName" class="u-inp" type="text" placeholder="例如：我的获客模板" /></div></div>
      <div class="u-modal-f"><button class="btn" @click="f.templateSaveOpen = false">取消</button><button class="btn primary" @click="f.saveTemplate()">保存</button></div>
    </div>
  </div>

  <!-- 画中画素材库 -->
  <div v-if="f.pipPickerOpen" class="u-mask" @click.self="f.pipPickerOpen = false">
    <div class="u-modal wide">
      <div class="u-modal-h"><h3>素材库 · 选择画中画</h3><button @click="f.pipPickerOpen = false">×</button></div>
      <div class="u-modal-b">
        <div class="u-thumbs">
          <div v-for="a in pips" :key="a.id" class="u-thumb" @click="pickPip(a)">
            <div v-if="isVideo(a.url)" class="ph">▶</div>
            <img v-else :src="a.url" :alt="a.name" />
            <div class="cap">{{ a.name }}</div>
          </div>
          <div v-if="!pips.length" class="u-empty" style="grid-column:1/-1">素材库为空</div>
        </div>
      </div>
      <div class="u-modal-f"><button class="btn" @click="f.pipPickerOpen = false">关闭</button></div>
    </div>
  </div>

  <!-- 预览成片 -->
  <div v-if="f.clip.previewOpen" class="u-mask" @click.self="f.clip.previewOpen = false">
    <div class="u-modal wide">
      <div class="u-modal-h"><h3>预览成片</h3><button @click="f.clip.previewOpen = false">×</button></div>
      <div class="u-modal-b">
        <div v-if="f.clip.videoUrl" class="step-player" style="margin-top:0">
          <MediaPlayer :src="f.clip.videoUrl" :poster="f.coverUrl || undefined" label="成片预览" />
        </div>
        <div v-else class="u-empty">暂无预览</div>
      </div>
      <div class="u-modal-f"><button class="btn" @click="f.clip.previewOpen = false">关闭</button></div>
    </div>
  </div>
</template>
