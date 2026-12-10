<script setup lang="ts">
import {ref,onMounted,onUnmounted} from 'vue'
import {X} from 'lucide-vue-next'
defineProps<{title:string;subtitle?:string;wide?:boolean;fullscreen?:boolean}>()
const emit=defineEmits<{close:[]}>()
const dialog=ref<HTMLDialogElement>()
onMounted(()=>{dialog.value?.showModal();document.body.style.overflow='hidden'})
onUnmounted(()=>{document.body.style.overflow=''})
</script>
<template>
  <dialog
    ref="dialog"
    class="modal"
    :class="{wide, fullscreen}"
    aria-labelledby="dialog-title"
    @cancel.prevent="emit('close')"
    @click="($event.target === dialog) && emit('close')"
  >
    <div class="modal-content">
      <header class="modal-heading">
        <div>
          <h2 id="dialog-title">{{title}}</h2>
          <p v-if="subtitle">{{subtitle}}</p>
        </div>
        <button class="icon-button" aria-label="关闭弹窗" @click="emit('close')"><X :size="20"/></button>
      </header>
      <div v-if="fullscreen" class="fullscreen-body">
        <slot/>
      </div>
      <slot v-else/>
    </div>
  </dialog>
</template>

<style scoped>
.modal.fullscreen {
  position: fixed;
  inset: 0;
  width: 100%;
  height: 100dvh;
  max-width: none;
  max-height: none;
  margin: 0;
  border: 0;
  border-radius: 0;
  box-shadow: none;
  overflow: hidden;
}
.fullscreen .modal-content {
  --page-gutter: clamp(14px, 2.4vw, 36px);
  display: flex;
  flex-direction: column;
  height: 100%;
  padding: 0;
}
.fullscreen .modal-heading {
  flex: none;
  align-items: center;
  margin: 0;
  padding: 12px var(--page-gutter);
  border-bottom: 1px solid var(--border);
}
.fullscreen .modal-heading > div {
  min-width: 0;
  overflow-wrap: anywhere;
}
.fullscreen .modal-heading > button {
  flex: none;
  margin: 0;
}
.fullscreen-body {
  flex: 1;
  min-height: 0;
  padding: 16px var(--page-gutter) 24px;
  overflow: auto;
}
</style>
