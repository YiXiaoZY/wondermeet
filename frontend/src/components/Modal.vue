<script setup lang="ts">
import {ref,onMounted,onUnmounted} from 'vue'
import {X} from 'lucide-vue-next'
defineProps<{title:string;subtitle?:string;wide?:boolean}>()
const emit=defineEmits<{close:[]}>()
const dialog=ref<HTMLDialogElement>()
onMounted(()=>{dialog.value?.showModal();document.body.style.overflow='hidden'})
onUnmounted(()=>{document.body.style.overflow=''})
</script>
<template><dialog ref="dialog" class="modal" :class="{wide}" aria-labelledby="dialog-title" @cancel.prevent="emit('close')" @click="($event.target === dialog) && emit('close')"><div class="modal-content"><header class="modal-heading"><div><h2 id="dialog-title">{{title}}</h2><p v-if="subtitle">{{subtitle}}</p></div><button class="icon-button" aria-label="关闭弹窗" @click="emit('close')"><X :size="20"/></button></header><slot/></div></dialog></template>
