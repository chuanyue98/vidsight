import { computed, ref, watch } from "vue";

const DIRECT_VIDEO_EXT_RE = /\.(?:mp4|webm|mov|m4v)(?:$|[?#])/i;
const DIRECT_AUDIO_EXT_RE = /\.(?:mp3|m4a|aac|wav|ogg|opus|flac)(?:$|[?#])/i;
export const YOUTUBE_EMBED_HOSTS = new Set(["www.youtube.com", "youtube.com", "www.youtube-nocookie.com", "youtube-nocookie.com"]);
const EMBEDDABLE_IFRAME_RULES = [
  { host: "player.bilibili.com", pathPrefix: "/" },
  ...Array.from(YOUTUBE_EMBED_HOSTS, (host) => ({ host, pathPrefix: "/embed/" })),
  { host: "player.vimeo.com", pathPrefix: "/video/" },
  { host: "music.163.com", pathPrefix: "/outchain/" },
  { host: "player.twitch.tv", pathPrefix: "/" },
  { host: "clips.twitch.tv", pathPrefix: "/embed" },
  { host: "www.dailymotion.com", pathPrefix: "/embed/" },
  { host: "dailymotion.com", pathPrefix: "/embed/" },
  { host: "geo.dailymotion.com", pathPrefix: "/player" },
  { host: "embed.ted.com", pathPrefix: "/" },
  { host: "w.soundcloud.com", pathPrefix: "/player/" },
  { host: "bandcamp.com", pathPrefix: "/EmbeddedPlayer" },
];

function isSafeMediaUrl(url) {
  return typeof url === "string" && (/^https?:\/\//i.test(url) || (url.startsWith("/") && !url.startsWith("//")));
}

function embedSource(url) {
  if (!url) return "";
  try {
    const parsed = new URL(url, window.location.origin);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return "";
    const allowed = EMBEDDABLE_IFRAME_RULES.some(
      (rule) => parsed.hostname === rule.host && parsed.pathname.startsWith(rule.pathPrefix)
    );
    if (!allowed) return "";
    if (YOUTUBE_EMBED_HOSTS.has(parsed.hostname) && !parsed.searchParams.has("enablejsapi")) {
      parsed.searchParams.set("enablejsapi", "1");
      return parsed.toString();
    }
    return url;
  } catch {
    return "";
  }
}

function selectPlayer({ video, archive }, proxyFailed) {
  if (!video) return { kind: "iframe", src: "about:blank" };
  const audio = archive?.files?.find((file) => file.type === "audio")?.path;
  if (audio) return { kind: "audio", src: audio };

  const media = isSafeMediaUrl(video.media_url) ? video.media_url : "";
  if (video.content_type === "audio") {
    if (video.platform === "local" && !media) return { kind: "local-text" };
    const embed = embedSource(video.embed_url);
    // 部分播客使用无扩展名的音频地址，平台页面则优先使用可嵌入的播放器。
    if (media && (DIRECT_AUDIO_EXT_RE.test(media) || (media !== video.source_url && !embed))) {
      return { kind: "audio", src: media };
    }
    return embed ? { kind: "iframe", src: embed } : { kind: "external-video" };
  }

  const archived = archive?.files?.find((file) => file.type === "video")?.path;
  if (archived) return { kind: "video", src: archived };
  if (video.platform === "local") return { kind: "local-text" };
  if (video.platform === "xiaohongshu") {
    return media ? { kind: "video", src: media } : { kind: "xhs-blocked" };
  }
  if (video.platform === "douyin") {
    if (proxyFailed || !video.external_id) return { kind: "douyin-blocked" };
    return {
      kind: "video",
      src: `/api/media-proxy?platform=douyin&id=${encodeURIComponent(video.external_id)}`,
      proxy: true,
    };
  }
  if (DIRECT_VIDEO_EXT_RE.test(media)) return { kind: "video", src: media };
  if (!video.embed_url) return { kind: "external-video" };
  const embed = video.embed_url !== video.source_url && embedSource(video.embed_url);
  return embed ? { kind: "iframe", src: embed } : { kind: "external-video" };
}

export function useWorkbenchMedia(props) {
  const proxyFailed = ref(false);
  const playerCoverError = ref(false);
  const onlineOnly = ref(false);
  const playbackError = ref(false);
  const embedded = ref(false);
  const fallbackEmbed = computed(() => {
    const { video, archive } = props.data || {};
    if (!video || video.embed_url === video.source_url || (!onlineOnly.value && archive?.files?.some(file =>
      ["audio", "video"].includes(file.type)))) return "";
    return embedSource(video.embed_url);
  });
  function switchEmbed() {
    if (!fallbackEmbed.value) return;
    embedded.value = true;
    playbackError.value = false;
  }
  const player = computed(() => {
    if (props.docMode) return { kind: "none" };
    const data = props.data || {};
    if (embedded.value && fallbackEmbed.value) return { kind: "iframe", src: fallbackEmbed.value };
    if (onlineOnly.value) return selectPlayer({ video: data.video }, proxyFailed.value);
    if (data.media_archive?.status === "missing" ||
      (data.media_archive && !data.media_archive.size_bytes && data.archive?.files?.some(f => f.type === data.media_archive.kind))) {
      return { kind: "missing" };
    }
    return selectPlayer(data, proxyFailed.value);
  });
  function switchOnline() {
    onlineOnly.value = true;
    playbackError.value = false;
  }

  function onLocalVideoError() {
    if (player.value.proxy) proxyFailed.value = true;
    else playbackError.value = true;
  }

  watch(() => props.data, () => {
    proxyFailed.value = false;
    playerCoverError.value = false;
    playbackError.value = false;
    onlineOnly.value = false;
    embedded.value = false;
  });
  return { player, playerCoverError, onLocalVideoError, playbackError, onlineOnly, switchOnline, fallbackEmbed, switchEmbed };
}
