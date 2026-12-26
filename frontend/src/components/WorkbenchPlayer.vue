<script setup>
import { computed, ref, watchEffect } from "vue";
import { debugLog } from "../lib/debug.js";
import MediaArchiveBar from "./MediaArchiveBar.vue";
import { useWorkbenchMedia, YOUTUBE_EMBED_HOSTS } from "../composables/useWorkbenchMedia.js";

const props = defineProps({
  videoId: { type: [String, Number], default: null },
  data: { type: Object, default: null },
  docMode: Boolean,
  citationTime: { type: Number, default: null },
});
const emit = defineEmits(["open-source", "restore", "playback", "time-change", "refresh"]);
const video = computed(() => props.data?.video);
const { player, playerCoverError, onLocalVideoError, playbackError, onlineOnly, switchOnline,
  fallbackEmbed, switchEmbed } = useWorkbenchMedia(props);
const hasOriginal = computed(() => /^https?:\/\//i.test(video.value?.source_url || video.value?.embed_url || ""));
const online = computed(() => onlineOnly.value || !(props.data?.archive?.files || []).some(f => ['audio', 'video'].includes(f.type)));
const playerRef = ref(null);
const mediaRef = ref(null);

function applyCitationTime(media, seconds) {
  if (!media?.readyState || !Number.isFinite(seconds) || seconds < 0 || seconds >= media.duration) return false;
  media.currentTime = seconds;
  return true;
}
function onLoadedMetadata(event) {
  if (applyCitationTime(event.currentTarget, props.citationTime)) return;
  emit('restore', event);
}
watchEffect(() => applyCitationTime(mediaRef.value, props.citationTime), { flush: 'post' });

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
    :class="{ 'is-audio': player.kind === 'audio', 'is-text-only': player.kind === 'local-text' }"
  >
    <div
      v-if="player.kind === 'local-text'"
      class="media-unavailable"
    >
      本地原文件未保留。仍可查看已保存的转写和摘要。
    </div>
    <div
      v-else-if="player.kind === 'missing'"
      class="media-unavailable"
    >
      找不到本地{{ video?.content_type === 'audio' ? '音频' : '视频' }}文件。已保存的文字内容不受影响。
    </div>
    <iframe
      v-else-if="player.kind === 'iframe'"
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
        @error="onLocalVideoError"
        @loadedmetadata="onLoadedMetadata"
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
        @loadedmetadata="onLoadedMetadata"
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
          这条记录没有可用的网页播放器。<br>
          <span style="color: var(--fg-muted); font-size: 12px; margin-top: 6px; display: inline-block;">
            可打开原网站观看。支持本地归档的记录可在下方单独保存。
          </span>
        </div>
        <button
          v-if="hasOriginal"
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
          可以尝试本地归档，无需重新总结。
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
          可尝试本地归档，或前往原站播放。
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
  <div
    v-if="!docMode && (playbackError || ['douyin-blocked', 'xhs-blocked'].includes(player.kind))"
    class="media-error"
  >
    <p
      v-if="playbackError"
      role="alert"
    >
      {{ online ? '在线媒体加载失败。原文和摘要仍可阅读。' : '本地副本无法播放，请检查文件是否存在或浏览器是否支持该格式。' }}
    </p>
    <button
      v-if="playbackError && fallbackEmbed"
      id="btn-wb-embed"
      type="button"
      class="vs-btn sm"
      @click="switchEmbed"
    >
      切换为平台播放器
    </button>
    <button
      v-if="hasOriginal && (!data?.media_archive || !playbackError)"
      type="button"
      class="vs-btn sm ghost"
      @click="emit('open-source')"
    >
      打开原网页
    </button>
  </div>
  <MediaArchiveBar
    v-if="!docMode && data?.media_archive && videoId"
    :key="videoId"
    :record-id="videoId"
    :initial="data.media_archive"
    :online="online"
    :playback-error="playbackError"
    @online="switchOnline"
    @open-source="emit('open-source')"
    @refresh="emit('refresh', $event)"
  />
</template>

<style scoped>
.media-unavailable { display: grid; place-items: center; height: 100%; padding: 18px; color: var(--fg-2); background: var(--ink-2); font-size: 13px; }
.is-text-only { aspect-ratio: auto; }
.media-error { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 8px; color: var(--warn); font-size: 13px; }
.media-error p { width: 100%; }
</style>
