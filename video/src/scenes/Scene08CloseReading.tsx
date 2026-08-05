import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame } from "remotion";
import { Backdrop } from "../components/Backdrop";
import { GlassCard } from "../components/GlassCard";
import { Grain } from "../components/Grain";
import { Subtitle } from "../components/Subtitle";
import { colors } from "../theme/colors";

const sentences = [
  { t: "00:42", text: "我们设计的转写管线能在普通笔记本上跑通。" },
  { t: "00:48", text: "关键在于 int8 量化与分段并行处理。" },
  { t: "00:55", text: "实测 30 分钟视频，CPU 上 4 分钟完成转写。" },
  { t: "01:03", text: "再交给 LLM 抽取要点，时间戳一并保留。" },
  { t: "01:11", text: "这样总结里的每一句，都能回溯到原话。" },
];

export const Scene08CloseReading: React.FC = () => {
  const frame = useCurrentFrame();
  const activeIdx = Math.min(sentences.length - 1, Math.floor(frame / 24));
  const playerProgress = interpolate(frame, [0, 150], [0, 100], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  return (
    <AbsoluteFill>
      <Backdrop drift={1.0} />
      <Grain />

      <AbsoluteFill
        style={{
          alignItems: "center",
          justifyContent: "center",
          flexDirection: "column",
          gap: 26,
        }}
      >
        <div style={{ display: "flex", gap: 22, alignItems: "flex-start" }}>
          <GlassCard width={700} radius={16} accent delay={0}>
            <div style={{ padding: "26px 32px" }}>
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  marginBottom: 18,
                }}
              >
                <div
                  style={{
                    fontSize: 12,
                    letterSpacing: "0.18em",
                    textTransform: "uppercase",
                    color: colors.gold8,
                  }}
                >
                  Close Reading · 逐句细读
                </div>
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: 6,
                    fontSize: 12,
                    color: colors.ok,
                    fontFamily: "'JetBrains Mono', monospace",
                  }}
                >
                  <span
                    style={{
                      width: 7,
                      height: 7,
                      borderRadius: "50%",
                      background: colors.ok,
                      boxShadow: `0 0 6px ${colors.ok}`,
                    }}
                  />
                  SYNC
                </div>
              </div>

              <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
                {sentences.map((s, i) => {
                  const isActive = i === activeIdx;
                  const isPast = i < activeIdx;
                  const reveal = interpolate(
                    frame,
                    [i * 6, i * 6 + 14],
                    [0, 1],
                    { extrapolateLeft: "clamp", extrapolateRight: "clamp" }
                  );
                  return (
                    <div
                      key={s.t}
                      style={{
                        display: "flex",
                        gap: 14,
                        alignItems: "flex-start",
                        opacity: reveal,
                        padding: "8px 12px",
                        borderRadius: 8,
                        background: isActive ? `${colors.gold3}88` : "transparent",
                        border: isActive ? `1px solid ${colors.gold6}55` : "1px solid transparent",
                        transform: `translateX(${isActive ? 4 : 0}px)`,
                      }}
                    >
                      <span
                        style={{
                          fontFamily: "'JetBrains Mono', monospace",
                          fontSize: 13,
                          color: isActive ? colors.gold10 : isPast ? colors.ink7 : colors.ink8,
                          padding: "2px 6px",
                          background: isActive ? `${colors.gold6}33` : `${colors.ink3}88`,
                          borderRadius: 4,
                          height: "fit-content",
                        }}
                      >
                        {s.t}
                      </span>
                      <span
                        style={{
                          fontSize: 17,
                          lineHeight: 1.55,
                          color: isActive
                            ? colors.ink11
                            : isPast
                            ? colors.ink7
                            : colors.ink9,
                          fontWeight: isActive ? 500 : 400,
                        }}
                      >
                        {s.text}
                      </span>
                    </div>
                  );
                })}
              </div>
            </div>
          </GlassCard>

          <div style={{ display: "flex", flexDirection: "column", gap: 12, width: 280 }}>
            <GlassCard width={280} height={158} radius={12} delay={20} variant="flat">
              <div
                style={{
                  width: "100%",
                  height: "100%",
                  background: `radial-gradient(circle at 50% 50%, ${colors.ink3}, ${colors.ink0})`,
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  position: "relative",
                }}
              >
                <div
                  style={{
                    width: 0,
                    height: 0,
                    borderLeft: `20px solid ${colors.gold7}`,
                    borderTop: `12px solid transparent`,
                    borderBottom: `12px solid transparent`,
                    filter: `drop-shadow(0 0 8px ${colors.gold7}88)`,
                  }}
                />
              </div>
            </GlassCard>
            <div
              style={{
                width: 280,
                padding: "10px 12px",
                background: colors.ink2,
                border: `1px solid ${colors.ink4}`,
                borderRadius: 10,
              }}
            >
              <div
                style={{
                  position: "relative",
                  height: 4,
                  background: colors.ink4,
                  borderRadius: 2,
                  marginBottom: 8,
                }}
              >
                <div
                  style={{
                    position: "absolute",
                    left: 0,
                    top: 0,
                    height: "100%",
                    width: `${playerProgress}%`,
                    background: `linear-gradient(90deg, ${colors.gold6}, ${colors.gold8})`,
                    borderRadius: 2,
                  }}
                />
              </div>
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  fontFamily: "'JetBrains Mono', monospace",
                  fontSize: 11,
                  color: colors.ink8,
                }}
              >
                <span>{sentences[activeIdx]?.t}</span>
                <span>01:18</span>
              </div>
            </div>
            <div
              style={{
                padding: "10px 14px",
                background: `${colors.gold3}55`,
                border: `1px solid ${colors.gold6}33`,
                borderRadius: 10,
                fontSize: 12,
                color: colors.gold10,
                lineHeight: 1.4,
                opacity: interpolate(frame, [30, 50], [0, 1], {
                  extrapolateLeft: "clamp",
                  extrapolateRight: "clamp",
                }),
              }}
            >
              点击任意一句 → 播放器跳转并同步高亮
            </div>
          </div>
        </div>
      </AbsoluteFill>

      <Subtitle
        primary="逐句细读，文字和视频同步高亮"
        secondary="Sentence-level close reading, synced to playback"
        delay={20}
        durationInFrames={150}
      />
    </AbsoluteFill>
  );
};
