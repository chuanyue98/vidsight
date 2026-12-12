import { afterEach, expect, it, vi } from "vitest";
import { enableAutoUnmount, mount } from "@vue/test-utils";
import WorkbenchPlayer from "../WorkbenchPlayer.vue";

enableAutoUnmount(afterEach);

it("抖音代理失败后显示归档提示，刷新后重试，已有归档时优先播放归档", async () => {
  const video = { platform: "douyin", external_id: "a/b" };
  const wrapper = mount(WorkbenchPlayer, { props: { data: { video } } });
  expect(wrapper.get("video").attributes("src")).toBe("/api/media-proxy?platform=douyin&id=a%2Fb");
  await wrapper.get("video").trigger("error");
  expect(wrapper.find("video").exists()).toBe(false);
  expect(wrapper.text()).toContain("本地归档");
  await wrapper.setProps({ data: { video } });
  expect(wrapper.find("video").exists()).toBe(true);
  const archive = { files: [{ type: "video", path: "/local/clip.mp4" }] };
  await wrapper.setProps({ data: { video, archive } });
  await wrapper.get("video").trigger("error");
  expect(wrapper.get("video").attributes("src")).toBe("/local/clip.mp4");
});

it("原生音频支持跳转，同步转发含 currentTarget 的播放进度与字幕时间", async () => {
  const video = { content_type: "audio", media_url: "/sample.ogg?track=1" };
  const onPlayback = vi.fn((event) => event.currentTarget);
  const wrapper = mount(WorkbenchPlayer, { props: { data: { video }, onPlayback } });
  const audio = wrapper.get("audio");
  audio.element.play = vi.fn().mockResolvedValue(undefined);
  wrapper.vm.seekTo(-1);
  wrapper.vm.seekTo(Infinity);
  expect(audio.element.play).not.toHaveBeenCalled();
  wrapper.vm.seekTo(12.5);
  expect(audio.element.play).toHaveBeenCalledOnce();
  await audio.trigger("timeupdate");
  expect(onPlayback).toHaveReturnedWith(audio.element);
  expect(wrapper.emitted("time-change")).toEqual([[12.5]]);
});

it("只转发当前嵌入播放器给出的有效时间", async () => {
  const video = { embed_url: "https://player.bilibili.com/player.html?test=1" };
  const wrapper = mount(WorkbenchPlayer, { props: { data: { video } } });
  const source = wrapper.get("iframe").element.contentWindow;
  const send = (data) => wrapper.vm.handlePlayerMessage({ source, origin: "https://player.bilibili.com", data });
  send("{");
  send({ type: "timeupdate", data: NaN });
  send(JSON.stringify({ type: "timeupdate", data: 15 }));
  await wrapper.setProps({ data: { video: { media_url: "/local/video.mp4" } } });
  send({ type: "timeupdate", data: 22 });
  expect(wrapper.emitted("time-change")).toEqual([[15]]);
});
