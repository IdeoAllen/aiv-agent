<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { useSession } from '../stores/session';
import { BRAND } from '../brand';
import { playTransition } from '../stores/transition';
import { humanizeError } from '../api/errors';
import { get } from '../api/http';
import { money } from '../stores/tiers';

const s = useSession();
const router = useRouter();
const mode = ref<'login' | 'register' | 'license'>('login');
// 零配置：首次启动已在 db.py::_seed_default_user 播种本机账号，
// 登录页默认填好，客户双击即用、无需记忆账号密码；仍可手动修改。
// 若部署方用 AIV_DEFAULT_ACCOUNT / AIV_DEFAULT_PASSWORD 改了播种值，
// 在这里改下面两个常量即可（或直接在输入框里改）。
const DEFAULT_ACCOUNT = 'review_v9';
const DEFAULT_PASSWORD = 'ReviewV9!2026';
const username = ref(DEFAULT_ACCOUNT);
const password = ref(DEFAULT_PASSWORD);
const confirm = ref('');
const invite = ref('');
const showPwd = ref(false);
const licenseCode = ref('');
const busy = ref(false);
const msg = ref('');
const lic = ref<any>(null);

const canSubmit = computed(() =>
  username.value.trim().length >= 3 && password.value.length >= 10 &&
  (mode.value !== 'register' || confirm.value === password.value));

// 本机授权门的错误码 → 中文提示（本地化映射，与后端码表保持一致）。
const LICENSE_ERRORS: Record<string, string> = {
  '激活码不存在': '激活码不存在', '设备码不匹配': '设备码不匹配',
  '激活码已过期': '激活码已过期', '激活码已回收': '激活码已回收',
  '激活码无产品权限': '激活码无产品权限',
  'not_found': '激活码不存在', 'machine_mismatch': '设备码不匹配',
  'expired': '激活码已过期', 'revoked': '激活码已回收',
  'no_permission': '激活码无产品权限', 'LICENSE_NOT_FOUND': '激活码不存在',
  'E1': '激活码不存在', 'E2': '设备码不匹配', 'E3': '激活码已过期',
  'E4': '激活码已回收', 'E5': '激活码无产品权限',
};
function mapErr(raw: string): string {
  for (const [k, v] of Object.entries(LICENSE_ERRORS)) if (raw.includes(k)) return v;
  return raw;
}

/** 首次进入：boot 校验期间显示过渡页，避免白屏 /「卡住」错觉。 */
onMounted(async () => {
  const booting = s.boot();
  await playTransition({
    title: '正在校验本机授权',
    label: '正在连接本地服务…',
    steps: ['校验本机环境', '读取授权状态', '载入工作台界面'],
    doneLabel: '准备就绪，正在进入…',
  });
  await booting;
  if (s.logged_in && s.licensed) router.push('/');
  else if (s.logged_in && !s.licensed) mode.value = 'license';
  get('/api/license/product')
    .then((p: any) => { if (p?.enabled) lic.value = p; })
    .catch(() => { /* 授权商品为可选项，取不到不展示 */ });
});

async function submit() {
  if (!canSubmit.value || busy.value) return;
  busy.value = true; msg.value = '';
  try {
    if (mode.value === 'register') {
      const r = await s.registerAccount(username.value.trim(), password.value, confirm.value,
                                        invite.value.trim());
      mode.value = 'login';
      password.value = ''; confirm.value = '';
      msg.value = r.message || '注册成功，请使用刚才的账号登录';
    } else {
      await s.loginAccount(username.value.trim(), password.value);
      if (s.licensed) {
        await playTransition({
          title: '正在进入工作台',
          steps: ['账号验证通过', '读取本机授权', '载入工作台界面'],
          doneLabel: '准备就绪，正在进入…',
        });
        router.push('/');
      } else {
        // 登录成功但未授权：先出过渡页，再切到本机授权页（用户明确诉求）。
        await playTransition({
          title: '正在进入本机授权',
          steps: ['账号验证通过', '读取本机设备码', '准备授权页'],
          doneLabel: '准备就绪，正在打开授权…',
        });
        mode.value = 'license'; msg.value = '';
      }
    }
  } catch (e: any) {
    msg.value = humanizeError(e.message) || '操作失败，请重试';
  } finally { busy.value = false; }
}

async function activate() {
  if (!licenseCode.value.trim() || busy.value) return;
  busy.value = true; msg.value = '';
  try {
    const r = await s.activate(licenseCode.value.trim());
    if (r.ok) {
      s.say('本机永久授权已激活');
      await playTransition({
        title: '正在进入工作台',
        steps: ['校验授权码', '绑定本机设备', '载入工作台界面'],
        doneLabel: '授权完成，正在进入…',
      });
      router.push('/');
    } else msg.value = mapErr(humanizeError(r.message) || '授权码无效');
  } catch (e: any) {
    msg.value = mapErr(humanizeError(e.message) || '激活失败');
  } finally { busy.value = false; }
}

/** 回到登录：恢复默认账号密码（从授权页返回 / 注册后返回都走这里）。 */
function backToLogin() {
  mode.value = 'login'; msg.value = '';
  username.value = DEFAULT_ACCOUNT; password.value = DEFAULT_PASSWORD; confirm.value = '';
}
/** 切到注册：清空预填值，避免把默认账号误当成要注册的新账号。 */
function toRegister() {
  mode.value = 'register'; msg.value = '';
  username.value = ''; password.value = ''; confirm.value = '';
}

function copyFp() {
  void navigator.clipboard?.writeText(s.machine_fp);
  s.say('机器码已复制，发给管理员获取授权码');
}
</script>

<template>
  <div class="auth-wrap">
    <div class="auth-shell">
      <!-- 叙事区：纸与墨，不用深色渐变品牌块 -->
      <aside class="story">
        <div class="story-top">
          <img class="mark" :src="BRAND.logo" :alt="BRAND.name" />
          <span class="wordmark">{{ BRAND.name }}</span>
          <span class="latin">{{ BRAND.latin }}</span>
        </div>
        <div class="story-body">
          <span class="eyebrow">本地视频工作台</span>
          <h1><span v-for="(l, i) in BRAND.heroLines" :key="i">{{ l }}<br /></span></h1>
          <span class="seal-line" />
          <p class="note">{{ BRAND.heroNote }}</p>
        </div>
        <div class="story-foot">{{ BRAND.heroFoot }}</div>
      </aside>

      <!-- 操作区 -->
      <main class="form-side">
        <div class="form-box">
          <div class="form-brand">
            <b>{{ BRAND.name }}</b><span>{{ BRAND.tagline }}</span>
          </div>

          <template v-if="mode !== 'license'">
            <h2>账号与本机授权</h2>
            <p class="muted">登录后继续你的创作。</p>
            <div class="tabs">
              <button :class="{ on: mode === 'login' }" @click="backToLogin">账号登录</button>
              <button :class="{ on: mode === 'register' }" @click="toRegister">注册账号</button>
            </div>

            <label class="fld">用户名
              <input v-model="username" type="text" placeholder="3–32位字母、数字、中文或_.-" />
            </label>
            <label class="fld">密码
              <span class="pwd-wrap">
                <input v-model="password" :type="showPwd ? 'text' : 'password'" placeholder="至少10位" />
                <button class="pwd-eye" @click="showPwd = !showPwd">{{ showPwd ? '隐藏' : '显示' }}</button>
              </span>
            </label>
            <label v-if="mode === 'register'" class="fld">确认密码
              <input v-model="confirm" type="password" placeholder="再次输入密码" />
            </label>
            <label v-if="mode === 'register'" class="fld">邀请码
              <input v-model="invite" type="text" placeholder="Web 版注册必填，向管理员索取" />
            </label>

            <button class="btn primary submit" :disabled="!canSubmit || busy" @click="submit">
              {{ busy ? '请稍候…' : mode === 'register' ? `注册${BRAND.name}账号` : '登录并验证授权' }}
            </button>

            <!-- 微信登录预留位：需要开放平台 AppID/Secret + 公网回调，本机版默认没有，
                 所以按钮置灰并写明原因，不做点了没反应的假入口。 -->
            <div class="wx-block">
              <span class="wx-or"><i />其他方式<i /></span>
              <button class="btn ghost submit wx-btn" disabled
                      title="需微信开放平台网站应用（AppID / Secret + 公网回调域名）后开通">
                微信扫码登录 · 未开通
              </button>
              <p class="wx-hint">当前用账号密码登录。开通微信登录需管理员配置开放平台资质与回调域名。</p>
            </div>
          </template>

          <template v-else>
            <h2>激活本机授权</h2>
            <p class="muted">当前账号：{{ s.account }}</p>
            <p v-if="lic" class="lic-price">
              买断价 ¥{{ money(lic.price_cents) }} · 显存 {{ lic.vram_gb }}G ·
              {{ lic.validity_days ? lic.validity_days + ' 天' : '终生' }}
            </p>
            <p class="lic-note">买断为线下交付：运维安装后签发授权码。</p>
            <div class="rule">设备ID：{{ s.machine_fp.slice(0, 16) || '—' }} · 一份授权绑定一个账号和一台机器。换机请联系管理员批准。</div>
            <label class="fld">本机机器码
              <span class="pwd-wrap">
                <input :value="s.machine_fp" type="text" readonly />
                <button class="pwd-eye" @click="copyFp">复制</button>
              </span>
            </label>
            <label class="fld">管理员授权码
              <input v-model="licenseCode" type="text" placeholder="粘贴管理员签发的授权码" />
            </label>
            <button class="btn primary submit" :disabled="!licenseCode.trim() || busy" @click="activate">
              {{ busy ? '验证中…' : '激活本机永久授权' }}
            </button>
            <button class="btn ghost submit" @click="backToLogin">返回账号登录</button>
          </template>

          <p v-if="msg" class="msg">{{ msg }}</p>
        </div>
      </main>
    </div>
  </div>
</template>

<style scoped>
.lic-price{margin:6px 0 0;font-size:12.5px;color:var(--seal);font-variant-numeric:tabular-nums}
.lic-note{margin:4px 0 0;font-size:12px;color:var(--ink3)}
/* 留白叙事：纸底稿纸、衬线大标题、一条朱砂线；无深色渐变品牌块、无重阴影。 */
.auth-wrap{height:100vh;display:flex;align-items:center;justify-content:center;background:var(--desk);padding:24px;overflow:auto}
.auth-shell{
  width:min(960px,100%);min-height:min(620px,calc(100vh - 48px));position:relative;
  display:grid;grid-template-columns:44% 56%;
  background:var(--sheet);border:1px solid var(--shell-line);border-radius:8px;
  box-shadow:var(--shell-shadow);overflow:hidden;
}
.auth-shell::before{content:"";position:absolute;top:0;left:0;right:0;height:2px;background:var(--seal);z-index:5}
.story{background:var(--paper);border-right:1px solid var(--rule);padding:38px 40px;display:flex;flex-direction:column}
.story-top{display:flex;align-items:baseline;gap:9px}
.mark{width:24px;height:24px;align-self:center;color:var(--tx)}
.wordmark{font-family:var(--serif);font-size:19px;font-weight:600;letter-spacing:.08em}
.latin{font-family:var(--num);font-size:9.5px;letter-spacing:.22em;color:var(--ink3)}
.story-body{margin:auto 0}
.eyebrow{display:block;font-size:11px;letter-spacing:.2em;color:var(--ink3);margin-bottom:18px}
.story-body h1{margin:0;font-family:var(--serif);font-size:34px;line-height:1.5;font-weight:600;letter-spacing:.02em;color:var(--tx)}
.seal-line{display:block;width:52px;height:2px;background:var(--seal);margin:22px 0 20px}
.note{white-space:pre-line;color:var(--ink2);font-size:13px;line-height:2;margin:0}
.story-foot{font-size:11.5px;color:var(--ink3);border-top:1px solid var(--rule);padding-top:16px}
.form-side{display:flex;align-items:center;justify-content:center;padding:40px 48px}
.form-box{width:100%;max-width:420px}
.form-brand{font-size:13px;margin-bottom:30px;display:flex;align-items:baseline;gap:12px}
.form-brand b{font-family:var(--serif);font-size:16px;font-weight:600}
.form-brand span{color:var(--ink3);font-size:12.5px}
.form-box h2{margin:0 0 4px;font-size:24px;font-family:var(--serif)}
.tabs{display:flex;gap:26px;margin:24px 0 22px;border-bottom:1px solid var(--rule)}
.tabs button{padding:8px 2px;color:var(--ink3);font-size:13px;border-bottom:2px solid transparent;margin-bottom:-1px}
.tabs button.on{color:var(--seal);border-bottom-color:var(--seal);font-weight:600}
.fld{display:block;font-size:12.5px;color:var(--ink2);margin-bottom:18px}
.fld input{margin-top:7px}
.pwd-wrap{position:relative;display:block}
.pwd-wrap input{padding-right:64px}
.pwd-eye{position:absolute;right:8px;top:50%;transform:translateY(-50%);color:var(--seal);font-size:12px;padding:4px 6px}
.submit{width:100%;margin-top:10px;padding:11px;font-size:13.5px}
.wx-block{margin-top:16px}
.wx-or{display:flex;align-items:center;gap:10px;font-size:11px;color:var(--ink3)}
.wx-or i{flex:1;height:1px;background:var(--rule)}
.wx-btn{margin-top:12px;opacity:.55;cursor:not-allowed}
.wx-hint{margin:8px 0 0;font-size:11px;line-height:1.7;color:var(--ink3);text-align:center}
.rule{padding:12px 14px;background:var(--panel2);border-left:2px solid var(--seal);color:var(--ink2);font-size:12.5px;line-height:1.8;margin:16px 0 20px}
.msg{margin-top:16px;padding:10px 13px;border:1px solid var(--rule2);border-left:2px solid var(--seal);color:var(--tx2);font-size:12.5px}
@media (max-width:800px){
  .auth-shell{grid-template-columns:1fr;min-height:auto}
  .story{display:none}
  .form-side{padding:36px 24px}
}
</style>
