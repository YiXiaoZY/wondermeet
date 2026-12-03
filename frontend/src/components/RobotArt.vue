<script setup lang="ts">
withDefaults(defineProps<{variant?:string;hero?:boolean}>(),{variant:'unitree',hero:false})
</script>
<template>
  <svg viewBox="0 0 360 310" class="robot-art" role="img" :aria-label="`${variant} 机器人概念插画，非产品实拍`">
    <defs>
      <linearGradient :id="`shell-${variant}-${hero}`" x1="0" y1="0" x2="1" y2=".7"><stop stop-color="#fdfefe"/><stop offset=".45" stop-color="#c7d4d9"/><stop offset="1" stop-color="#7f949e"/></linearGradient>
      <linearGradient :id="`dark-${variant}-${hero}`" x1="0" y1="0" x2="1" y2="1"><stop stop-color="#344b58"/><stop offset="1" stop-color="#0e1e27"/></linearGradient>
      <linearGradient :id="`visor-${variant}-${hero}`" x1="0" y1="0" x2="1" y2="1"><stop stop-color="#223e49"/><stop offset=".6" stop-color="#081922"/><stop offset="1" stop-color="#466674"/></linearGradient>
      <radialGradient :id="`glow-${variant}-${hero}`"><stop stop-color="#8cebdc" stop-opacity=".55"/><stop offset="1" stop-color="#8cebdc" stop-opacity="0"/></radialGradient>
      <filter :id="`shadow-${variant}-${hero}`" x="-70%" y="-30%" width="240%" height="180%"><feDropShadow dx="4" dy="12" stdDeviation="8" flood-color="#29454f" flood-opacity=".16"/></filter>
    </defs>
    <ellipse cx="180" cy="286" rx="112" ry="14" fill="#537b82" opacity=".10"/>
    <ellipse cx="180" cy="200" rx="148" ry="130" :fill="`url(#glow-${variant}-${hero})`"/>
    <g :filter="`url(#shadow-${variant}-${hero})`" :transform="hero?'translate(0 -5)':'translate(0 4)'">
      <path d="m154 187-8 42 1 39 19 1 9-42 3-34m8-4 0 39 14 42 20-3-13-44-1-40" :fill="`url(#dark-${variant}-${hero})`"/>
      <path d="m151 198 21 4-7 30-17-2zm38 1 18-5 0 31-17 7z" :fill="`url(#shell-${variant}-${hero})`"/>
      <circle cx="157" cy="236" r="8" fill="#1a303c"/><circle cx="200" cy="235" r="8" fill="#1a303c"/>
      <path d="m149 244 15 1-5 28-15 1zm46 0 15-3 9 28-15 4z" :fill="`url(#shell-${variant}-${hero})`"/>
      <path d="m144 269 18 0 3 11-31 0q-4-7 10-11m60-1 17-3 14 11q4 6-6 6h-26z" fill="#243945"/>
      <rect x="153" y="173" width="53" height="30" rx="13" :fill="`url(#dark-${variant}-${hero})`"/>
      <circle cx="146" cy="114" r="15" fill="#203642"/><circle cx="214" cy="114" r="15" fill="#203642"/>
      <path d="M151 102q29-16 58 0l-7 69q-23 17-46 0z" :fill="`url(#shell-${variant}-${hero})`"/>
      <path d="m155 110 47 0-4 28-37-1z" :fill="variant==='booster'?'#e59e69':`url(#dark-${variant}-${hero})`"/>
      <path d="m164 145 32 0-2 20-27-1z" fill="#a8bbc1"/><path d="M173 151h15" stroke="#e9f4f4" stroke-width="2"/>
      <circle cx="180" cy="122" r="4" fill="#5ee4d1"/><circle cx="180" cy="122" r="8" fill="none" stroke="#5ee4d1" opacity=".2"/>
      <path d="m133 113-12 41 11 7 17-38m65-1 16 38 12-7-14-42" :fill="`url(#shell-${variant}-${hero})`"/>
      <circle cx="127" cy="161" r="9" fill="#1b323e"/><circle cx="237" cy="160" r="9" fill="#1b323e"/>
      <path d="m120 165 14 0 1 31-13 3zm110 1 14-3 8 31-13 4z" :fill="`url(#shell-${variant}-${hero})`"/>
      <path d="m122 196 12-1 3 12-6 9-9-6zm118-1 12-2 7 13-5 9-11-7z" fill="#263b45"/>
      <rect x="170" y="84" width="20" height="20" rx="7" fill="#243d47"/>
      <path d="M154 59q0-27 26-27t28 27l-4 25q-24 19-47-1z" :fill="variant==='future_dynamics'?`url(#dark-${variant}-${hero})`:`url(#shell-${variant}-${hero})`"/>
      <path d="M157 58q23-10 47 0l-3 19q-21 11-41 0z" :fill="`url(#visor-${variant}-${hero})`"/>
      <path d="M165 65h12m9 0h10" stroke="#80f3df" stroke-width="2.5" stroke-linecap="round"/>
      <path d="M161 44q21-12 36 0" fill="none" stroke="white" stroke-opacity=".7" stroke-width="2"/>
      <path d="m160 106-2 29m43-30-3 27" stroke="white" stroke-opacity=".6" stroke-width="2"/>
    </g>
    <g v-if="hero" fill="none" stroke="#5aaba1" stroke-opacity=".25"><ellipse cx="180" cy="285" rx="136" ry="23"/><ellipse cx="180" cy="285" rx="158" ry="32"/><path d="M55 115h55m-28-27v55m172 58h41m-20-20v40"/></g>
  </svg>
</template>
