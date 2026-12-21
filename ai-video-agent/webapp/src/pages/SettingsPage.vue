<script setup lang="ts">
/** 设置：外观 / 账号 / 授权 / 全局水印 / 高级能力 / 关于（ADR-0019 / 0022） */
import { onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { get, post } from '../api/http';
import { useSession } from '../stores/session';
import { useJobs } from '../stores/jobs';
import { useMedia } from '../stores/media';
import { BRAND, THEMES, THEME_GROUPS } from '../brand';
const s = useSession();
const router = useRouter();
const jobs = useJobs();
const m = useMedia();
const health = ref<any>({});

onMounted(async () => { health.value = await get('/api/health'); await m.boot(); });

async function runExample() {
  const r = await post('/api/projects/example');
  await jobs.run(r.id, 'example');
  s.say('离线示例已启动（零网络、示意素材）');
  router.push(`/project/${r.id}/step/1`);
}
async function saveWatermark() { await m.save(); s.say('水印配置已保存'); }
function resetWatermark() {
  Object.assign(m.state.watermark, { enabled: false, timestamp: true, text: '',
                                    font_size: 24, color: '#ffffff', opacity: 0.6 });
  void saveWatermark(); s.say('重置水印配置');
}
function replayGuide() { window.dispatchEvent(new Event('aiv-guide-replay')); }
function openClassic() { window.open('/classic/', '_blank'); }
</script>

<template>
  <div class="page">
    <h2>设置</h2>
    <div class="card" style="margin-bottom:14px">
      <h3>外观</h3>
      <p class="muted" style="margin:0 0 10px">{{ THEMES.length }} 套配色按组切换；换肤不改变任何流程或数据。</p>
      <div v-for="g in THEME_GROUPS" :key="g.id" class="tgroup">
        <div class="muted" style="margin:0 0 6px">{{ g.name }} · {{ g.note }}</div>
        <div class="seg" style="display:inline-flex">
          <button v-for="t in THEMES.filter(x => x.group === g.id)" :key="t.id"
                  :class="{ on: s.theme === t.id }" :title="t.note"
                  @click="s.setTheme(t.id)">{{ t.name }}</button>
        </div>
      </div>
      <div class="row" style="margin-top:12px;flex-wrap:wrap;align-items:center">
        <span class="muted">统一底座：单进程 · 单端口 · 双界面 · {{ THEMES.length }} 主题</span>
        <span class="spacer" />
        <button class="btn ghost sm" @click="openClassic">打开 4.0 经典界面 ↗</button>
      </div>
    </div>
    <div class="card" style="margin-bottom:14px">
      <h3>账号</h3>
      <div class="row">
        <span>当前登录：<b>{{ s.account || '未登录' }}</b></span>
        <span class="spacer" />
        <button class="btn sm" @click="s.logout(); s.say('已退出')">退出登录</button>
      </div>
    </div>
    <div class="card" style="margin-bottom:14px">
      <h3>授权状态</h3>
      <div class="row">
        <span>{{ s.licensed ? '已激活（买断）' : '未激活' }}</span>
        <span class="spacer" />
        <span class="muted">机器码 {{ s.machine_fp }}</span>
      </div>
    </div>
    <div class="card" style="margin-bottom:14px">
      <h3>全局水印</h3>
      <div class="u-row tight" style="margin-top:10px">
        <label class="u-check"><input v-model="m.state.watermark.enabled" type="checkbox" @change="saveWatermark" />启用水印</label>
        <label class="u-check"><input v-model="m.state.watermark.timestamp" type="checkbox" @change="saveWatermark" />时间戳显示</label>
      </div>
      <div class="u-row2" style="margin-top:12px">
        <div class="u-field"><label>自定义内容</label><input v-model="m.state.watermark.text" class="u-inp" type="text" placeholder="输入水印内容" @change="saveWatermark" /></div>
        <div class="u-field"><label>字号大小</label><input v-model.number="m.state.watermark.font_size" class="u-inp" type="number" min="8" @change="saveWatermark" /></div>
        <div class="u-field"><label>字号颜色</label><input v-model="m.state.watermark.color" class="u-color" type="color" @change="saveWatermark" /></div>
        <div class="u-field"><label>透明度</label><input v-model.number="m.state.watermark.opacity" class="u-range" type="range" min="0" max="1" step="0.1" @change="saveWatermark" /></div>
      </div>
      <div class="u-btns"><button class="btn sm" @click="saveWatermark">保存</button><button class="btn ghost sm" @click="resetWatermark">重置水印配置</button></div>
    </div>
    <div class="card" style="margin-bottom:14px">
      <h3>高级能力</h3>
      <div class="row" style="flex-wrap:wrap">
        <button class="btn" @click="router.push('/models')">服务与模型配置</button>
        <button class="btn" @click="router.push('/history')">运行记录 / 发布记录</button>
      </div>
    </div>
    <div class="card">
      <h3>关于</h3>
      <div class="abt-head">
        <img :src="BRAND.logo" alt="一念" class="abt-logo" />
        <div>
          <p class="muted">{{ BRAND.fullName }} · 本地运行 · 服务状态：{{ health.ok ? '正常' : '异常' }}</p>
          <p class="muted">免费好用的口播视频工作台，贴一条链接就能自动出片。更多免费工具，欢迎到官方产品页下载。</p>
        </div>
      </div>
      <div class="abt-kv">
        <div><span>适用场景</span><b>短视频口播 · 文案改写 · 一键成片</b></div>
        <div><span>支持内容</span><b>分享链接文案 · 竖屏 1080×1920 成片 · 自动字幕 · 封面</b></div>
        <div><span>使用方式</span><b>贴链接全自动出片，本地导出，免账号免密钥</b></div>
      </div>
      <div class="row" style="margin-top:12px;flex-wrap:wrap">
        <button class="btn ghost" @click="runExample">运行离线示例</button>
        <button class="btn ghost" @click="replayGuide">重放新手引导</button>
      </div>
      <div class="abt-foot">
        <a class="abt-link" href="https://product.yczh.tech/" target="_blank"
           rel="noopener noreferrer"
           title="前往官方产品宣传页，浏览并下载更多产品">下载更多产品 <span>↗</span></a>
        <span class="abt-copy">© 2026 元乘智绘 · 保留所有权利</span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.page h2{font-family:var(--serif);font-size:26px;margin:0 0 22px;font-weight:600}
.page .card{margin-bottom:16px}
.tgroup{margin-bottom:12px}
.tgroup:last-child{margin-bottom:0}
/* 关于：品牌三要素（徽标 / 版权 / 官方产品页入口），收敛在本页底部一行 */
.abt-head{display:flex;gap:14px;align-items:flex-start}
.abt-logo{width:44px;height:44px;flex:none}
.abt-head p{margin:2px 0 0}
.abt-kv{margin:14px 0 0;display:grid;gap:6px}
.abt-kv>div{display:flex;gap:10px;font-size:13px;line-height:1.6}
.abt-kv span{flex:none;width:64px;color:var(--tx3)}
.abt-kv b{font-weight:500;color:var(--tx2)}
.abt-foot{display:flex;align-items:center;justify-content:space-between;gap:10px;
  margin-top:16px;padding-top:12px;border-top:1px solid var(--rule);flex-wrap:wrap}
.abt-link{color:var(--gold);font-weight:600;font-size:13px;text-decoration:none;white-space:nowrap}
.abt-link:hover{text-decoration:underline;text-underline-offset:3px}
.abt-link span{font-size:11px}
.abt-copy{color:var(--tx3);font-size:11px;white-space:nowrap}
</style>
