import { describe, it, expect } from "vitest";
import { readTranscriptStream } from "../transcript.js";

// 造一个 SSE 响应：chunks 是按网络到达顺序切分的字符串片段，
// 用来验证跨 chunk 的半条事件也能被正确拼回来。
function fakeResponse(chunks, { ok = true, status = 200, body = true } = {}) {
  const encoder = new TextEncoder();
  let i = 0;
  return {
    ok,
    status,
    body: body
      ? {
        getReader: () => ({
          read: async () =>
            i < chunks.length
              ? { done: false, value: encoder.encode(chunks[i++]) }
              : { done: true, value: undefined },
        }),
      }
      : null,
  };
}

const sse = (obj) => `data: ${JSON.stringify(obj)}\n\n`;

describe("readTranscriptStream", () => {
  it("依次交付每条事件", async () => {
    const seen = [];
    await readTranscriptStream(
      fakeResponse([sse({ step: 0 }), sse({ step: 1 }), sse({ result: true, text: "文案" })]),
      (ev) => seen.push(ev),
    );
    expect(seen).toEqual([{ step: 0 }, { step: 1 }, { result: true, text: "文案" }]);
  });

  it("onEvent 抛出的错误会向外传递，不被吞掉", async () => {
    // 面板正是靠 `throw new Error(ev.error)` 把错误事件变成界面上的提示；
    // 一旦这里被 catch 吞掉，用户就只会看到进度条自己停下、没有任何原因。
    await expect(
      readTranscriptStream(fakeResponse([sse({ error: "抓取失败" })]), (ev) => {
        if (ev.error) throw new Error(ev.error);
      }),
    ).rejects.toThrow("抓取失败");
  });

  it("跳过无法解析的 JSON，但继续处理后续事件", async () => {
    const seen = [];
    await readTranscriptStream(
      fakeResponse(["data: {坏掉的\n\n", sse({ step: 2 })]),
      (ev) => seen.push(ev),
    );
    expect(seen).toEqual([{ step: 2 }]);
  });

  it("忽略非 data: 开头的行（SSE 注释、心跳）", async () => {
    const seen = [];
    await readTranscriptStream(
      fakeResponse([": keep-alive\n\n", sse({ step: 1 })]),
      (ev) => seen.push(ev),
    );
    expect(seen).toEqual([{ step: 1 }]);
  });

  it("拼接跨 chunk 断开的事件", async () => {
    const seen = [];
    const whole = sse({ step: 3, text: "被切开的一条" });
    await readTranscriptStream(
      fakeResponse([whole.slice(0, 12), whole.slice(12)]),
      (ev) => seen.push(ev),
    );
    expect(seen).toEqual([{ step: 3, text: "被切开的一条" }]);
  });

  it("交付结尾没有空行分隔的最后一条事件", async () => {
    const seen = [];
    await readTranscriptStream(
      fakeResponse([`data: ${JSON.stringify({ done: true })}`]),
      (ev) => seen.push(ev),
    );
    expect(seen).toEqual([{ done: true }]);
  });

  it("响应不是 2xx 时直接抛错", async () => {
    await expect(
      readTranscriptStream(fakeResponse([], { ok: false, status: 500 }), () => {}),
    ).rejects.toThrow("HTTP 500");
  });

  it("取消已收到响应头的流并释放 reader", async () => {
    const controller = new AbortController();
    let cancelled = false;
    const body = new ReadableStream({ cancel() { cancelled = true; } });
    const reading = readTranscriptStream({ ok: true, body }, () => {}, controller.signal);
    expect(body.locked).toBe(true);

    controller.abort();

    await expect(reading).rejects.toMatchObject({ name: "AbortError" });
    expect(cancelled).toBe(true);
    expect(body.locked).toBe(false);
  });

  it("没有响应体时抛错", async () => {
    await expect(
      readTranscriptStream(fakeResponse([], { body: false }), () => {}),
    ).rejects.toThrow("不含流式响应体");
  });
});
