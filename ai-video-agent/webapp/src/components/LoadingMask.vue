<script setup lang="ts">
/** 4.0 `project-layout` 全局 loading 遮罩 1:1 复刻（ADR-0048）。
 *  mask > bgBox(420×260) > content-wrap > 4 根 grow 动画 bar + 文案 + 进度条。
 *  4.0 原实现：index-BIv-nh2h.js / index-CJDPZBG_.css（data-v-7b4e5679）。
 *  进度条为本次明确诉求补齐；样式全走 6 主题 CSS 变量，不硬编码 4.0 品牌色。 */
import { useLoading } from '../stores/loading';

const L = useLoading();
</script>

<template>
  <div v-if="L.isShow" class="lm-mask" role="status" aria-live="polite">
    <div class="lm-box">
      <button v-if="L.closable" class="lm-x" type="button" aria-label="关闭" @click="L.closeMask()">×</button>
      <div class="lm-wrap">
        <div class="lm-bars"><i /><i /><i /><i /></div>
        <div class="lm-text">{{ L.message }}</div>
        <div class="lm-bar" :class="{ det: L.progressMode }" role="progressbar"
             :aria-valuenow="L.percent" aria-valuemin="0" aria-valuemax="100">
          <i v-if="L.progressMode" :style="{ width: L.percent + '%' }" />
          <i v-else />
        </div>
        <div v-if="L.progressMode" class="lm-pct">当前进度 {{ L.percent }}%</div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.lm-mask{
  position:fixed;inset:0;z-index:3000;
  background:rgba(15,23,42,.4);
  backdrop-filter:blur(4px);-webkit-backdrop-filter:blur(4px);
}
.lm-box{
  position:absolute;top:50%;left:50%;transform:translate(-50%,-50%);
  width:min(420px,calc(100vw - 40px));height:260px;
  background:var(--sheet);border:1px solid var(--rule2);border-radius:24px;
  box-shadow:var(--shadow);display:flex;align-items:center;justify-content:center;
  animation:lm-in .3s cubic-bezier(.4,0,.2,1);
}
@keyframes lm-in{from{opacity:0;transform:translate(-50%,-45%)}to{opacity:1;transform:translate(-50%,-50%)}}
.lm-x{
  position:absolute;top:16px;right:16px;width:32px;height:32px;
  display:flex;align-items:center;justify-content:center;
  border:0;border-radius:8px;background:transparent;color:var(--ink3);
  font-size:24px;line-height:1;cursor:pointer;transition:all .2s ease;
}
.lm-x:hover{background:rgba(255,255,255,.12);color:var(--tx);transform:scale(1.1)}
.lm-x:active{transform:scale(.95)}
.lm-wrap{display:flex;flex-direction:column;align-items:center;justify-content:center;width:100%}
/* 4.0 原生 4 根 grow bar：--uib-size 40px / --uib-speed 1s / --uib-stroke 4px */
.lm-bars{
  --uib-size:40px;--uib-speed:1s;--uib-stroke:4px;
  display:flex;align-items:center;justify-content:space-between;
  width:var(--uib-size);height:calc(var(--uib-size) * .9);
}
.lm-bars i{
  width:var(--uib-stroke);height:100%;border-radius:2px;
  background:var(--seal);box-shadow:0 2px 8px var(--rule2);
  animation:lm-grow var(--uib-speed) ease-in-out infinite;
}
.lm-bars i:nth-child(1){animation-delay:calc(var(--uib-speed) * -.45)}
.lm-bars i:nth-child(2){animation-delay:calc(var(--uib-speed) * -.3)}
.lm-bars i:nth-child(3){animation-delay:calc(var(--uib-speed) * -.15)}
@keyframes lm-grow{0%,100%{transform:scaleY(.3)}50%{transform:scaleY(1)}}
.lm-text{margin-top:24px;color:var(--ink2);font-weight:500;font-size:16px;letter-spacing:.5px}
/* ADR-0069: indeterminate until the backend reports a real percent,
   then switch to 4.0 generation-progress-dialog style determinate bar. */
.lm-bar{width:240px;height:4px;border-radius:2px;background:rgba(255,255,255,.12);overflow:hidden;margin-top:20px}
.lm-bar i{
  display:block;width:44%;height:100%;border-radius:2px;background:var(--seal);
  animation:lm-slide 1.5s linear infinite;
}
@keyframes lm-slide{from{transform:translateX(-100%)}to{transform:translateX(330%)}}
.lm-bar.det i{animation:none;width:0;transition:width .25s linear}
.lm-pct{margin-top:12px;color:var(--ink3);font-size:12px;font-family:var(--num)}
@media (prefers-reduced-motion:reduce){
  .lm-box{animation:none}.lm-bars i,.lm-bar i{animation:none}
}
</style>
