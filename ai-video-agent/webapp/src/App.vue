<script setup lang="ts">
import { useSession } from './stores/session';
const s = useSession();
</script>

<template>
  <router-view />
  <div v-if="s.toast" class="toast">{{ s.toast }}</div>
</template>
