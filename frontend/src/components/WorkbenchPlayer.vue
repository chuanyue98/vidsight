<script setup>
import { computed, ref } from "vue";
import { debugLog } from "../lib/debug.js";
import { useWorkbenchMedia, YOUTUBE_EMBED_HOSTS } from "../composables/useWorkbenchMedia.js";

const props = defineProps({
  videoId: { type: [String, Number], default: null },
  data: { type: Object, default: null },
  docMode: Boolean,
});
const emit = defineEmits(["open-source", "restore", "playback", "time-change"]);
const video = computed(() => props.data?.video);
const { player, playerCoverError, onLocalVideoError } = useWorkbenchMedia(props);
const playerRef = ref(null);
const mediaRef = ref(null);

function seekTo(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) return;
  const iframe = playerRef.value;
  const localVideo = mediaRef.value;

  debugLog("[Player] Seeking to:", seconds);

  if (localVideo) {
    localVideo.currentTime = seconds;
    localVideo.play().catch(() => {});
    return;
  }

  if (!iframe || !iframe.src || iframe.src === "about:blank") return;

  // Derive the exact origin of the embedded iframe so postMessage only
  // targets the intended frame instead of broadcasting to any origin.
  const playerUrl = new URL(iframe.src);
  if (playerUrl.hostname === "player.bilibili.com") {
    iframe.contentWindow?.postMessage({ type: "seek", data: seconds }, playerUrl.origin);
  } else if (YOUTUBE_EMBED_HOSTS.has(playerUrl.hostname)) {
    iframe.contentWindow?.postMessage(JSON.stringify({ event: "command", func: "seekTo", args: [seconds, true] }), playerUrl.origin);
  }
}

function handlePlayerMessage(event) {
  const iframe = playerRef.value;
  if (!iframe || event.source !== iframe.contentWindow) return;
  try {
    if (event.origin !== new URL(iframe.src, window.location.href).origin) return;
    const data = typeof event.data === "string" ? JSON.parse(event.data) : event.data;
    const time = data?.event === "infoDelivery"
      ? data.info?.currentTime : data?.type === "timeupdate" ? data.data : null;
    if (typeof time === "number" && Number.isFinite(time)) {
      emit("time-change", time);
    }
  } catch { /* Ignore malformed player messages. */ }
}

function onTimeUpdate(event) {
  emit("playback", event);
  emit("time-change", event.target.currentTime);
}

defineExpose({ seekTo, handlePlayerMessage });
</script>

<template>
  <div
    v-show="!docMode"
    id="wb-player-wrap"
    class="vs-player"
    :class="{ 'is-audio': player.kind === 'audio' }"
  >
    <iframe
      v-if="player.kind === 'iframe'"
      id="wb-player"
      ref="playerRef"
      style="position:absolute; inset:0; width:100%; height:100%; border:0;"
      :src="player.src"
      :title="video?.title ? `视频播放器：${video.title}` : '视频播放器'"
      allowfullscreen
    />
    <div
      v-else-if="player.kind === 'audio'"
      id="wb-audio-player-container"
      class="vs-audio-card"
    >
      <div class="vs-audio-meta">
        <img
          v-if="video?.pic && !playerCoverError"
          :src="video.pic"
          alt=""
          class="vs-audio-cover"
          referrerpolicy="no-referrer"
          @error="playerCoverError = true"
        >
        <div
          v-else
          class="vs-audio-cover vs-audio-cover-fallback"
        >
          <span class="material-symbols-outlined mi-md">podcasts</span>
        </div>
        <div class="vs-audio-info">
          <div class="vs-audio-title">
            {{ video?.title || '音频播放' }}
          </div>
          <div class="vs-audio-owner">
            {{ video?.owner || video?.author || '音频播客' }}
          </div>
        </div>
      </div>
      <audio
        id="local-audio"
        :key="videoId"
        ref="mediaRef"
        controls
        class="vs-audio-player"
        :src="player.src"
        @loadedmetadata="emit('restore', $event)"
        @timeupdate="onTimeUpdate"
        @pause="emit('playback', $event)"
        @ended="emit('playback', $event)"
      />
    </div>
    <div
      v-else-if="player.kind === 'video'"
      id="wb-local-player-container"
      style="width:100%; height:100%;"
    >
      <video
        id="local-video"
        :key="videoId"
        ref="mediaRef"
        controls
        :src="player.src"
        style="width:100%; height:100%; border-radius:8px; background:#000;"
        @loadedmetadata="emit('restore', $event)"
        @timeupdate="onTimeUpdate"
        @pause="emit('playback', $event)"
        @ended="emit('playback', $event)"
        @error="onLocalVideoError"
      />
    </div>
    <div
      v-else-if="player.kind === 'external-video'"
      id="wb-external-player-container"
      class="vs-external-preview"
    >
      <img
        v-if="video?.pic && !playerCoverError"
        :src="video.pic"
        alt=""
        class="vs-external-cover"
        referrerpolicy="no-referrer"
        @error="playerCoverError = true"
      >
      <div class="vs-external-overlay">
        <span
          class="material-symbols-outlined mi-lg"
          style="color: var(--fg-muted); margin-bottom: 8px;"
        >smart_display</span>
        <div style="color: var(--fg-2); font-size: 13px; text-align: center; max-width: 82%;">
          该平台暂不支持第三方内嵌播放。<br>
          <span style="color: var(--fg-muted); font-size: 12px; margin-top: 6px; display: inline-block;">
            可在原网站观看，或开启 <strong>“本地归档”</strong> 后重新解析以本地播放。
          </span>
        </div>
        <button
          id="btn-wb-open-external"
          type="button"
          class="vs-btn sm primary"
          style="margin-top: 12px;"
          @click="emit('open-source')"
        >
          <span class="material-symbols-outlined mi-sm">open_in_new</span>{{ video?.content_type === 'audio' ? '打开原音频链接' : '打开原视频链接' }}
        </button>
      </div>
    </div>
    <div
      v-else-if="player.kind === 'xhs-blocked'"
      id="wb-local-player-container"
      style="display:flex; align-items:center; justify-content:center; flex-direction:column; background:var(--ink-2); border-radius:8px; border:1px solid var(--line); height:100%;"
    >
      <span
        class="material-symbols-outlined mi-lg"
        style="color: var(--fg-muted); margin-bottom: 12px;"
      >videocam_off</span>
      <div style="color: var(--fg-2); font-size: 13px; text-align: center; max-width: 80%;">
        小红书视频链接已过期或不可直接播放。<br>
        <span style="color: var(--fg-muted); font-size: 12px; margin-top: 6px; display: inline-block;">
          请在左侧设置中开启 <strong>“本地归档”</strong> 后重新解析，即可在 Vidsight 内永久观看。
        </span>
      </div>
    </div>
    <div
      v-else-if="player.kind === 'douyin-blocked'"
      id="wb-local-player-container"
      style="display:flex; align-items:center; justify-content:center; flex-direction:column; background:var(--ink-2); border-radius:8px; border:1px solid var(--line);"
    >
      <span
        class="material-symbols-outlined mi-lg"
        style="color: var(--fg-muted); margin-bottom: 12px;"
      >videocam_off</span>
      <div style="color: var(--fg-2); font-size: 13px; text-align: center; max-width: 80%;">
        抖音已限制第三方网页直接播放。<br>
        <span style="color: var(--fg-muted); font-size: 12px; margin-top: 6px; display: inline-block;">
          若需在 Vidsight 内直接观看此视频，请在左侧设置中开启 <strong>“本地归档”</strong>，然后重新解析。
        </span>
      </div>
    </div>
    <iframe
      v-else
      id="wb-player"
      ref="playerRef"
      title="视频播放器"
      style="position:absolute; inset:0; width:100%; height:100%; border:0;"
      src="about:blank"
      allowfullscreen
    />
  </div>
</template>
