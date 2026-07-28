import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame } from "remotion";
import { Backdrop } from "../components/Backdrop";
import { Chip } from "../components/Chip";
import { GlassCard } from "../components/GlassCard";
import { Grain } from "../components/Grain";
import { Subtitle } from "../components/Subtitle";
import { colors } from "../theme/colors";

const transcript = [
  { t: "00:04", text: "今天聊聊本地 ASR 的工作流。" },
  { t: "00:09", text: "faster-whisper 在 CPU 上也能跑。" },
  { t: "00:15", text: "支持 funasr 与云端 OpenAI 兼容接口。" },
  { t: "00:22", text: "转写结果带时间戳，可直接喂给 LLM。" },
];

export const Scene06ASR: React.FC = () => {
  const frame = useCurrentFrame();

  const bars = Array.from({ length: 64 }, (_, i) => {
    const phase = (frame - i * 1.5) * 0.25;
    const base = Math.abs(Math.sin(phase) * Math.cos(phase * 0.5));
    const height = 0.18 + base * 0.82;
    return height;
  });

  return (
    <AbsoluteFill>
      <Backdrop drift={0.9} />
      <Grain />

      <AbsoluteFill
        style={{
          alignItems: "center",
          justifyContent: "center",
          flexDirection: "column",
          gap: 38,
        }}
      >
        <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
          <Chip variant="gold" delay={0}>本地 ASR</Chip>
          <Chip variant="ghost" delay={6} mono>faster-whisper</Chip>
          <Chip variant="ghost" delay={12} mono>funasr</Chip>
          <Chip variant="ghost" delay={18} mono>cloud openai-compatible</Chip>
        </div>

        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            gap: 4,
            height: 160,
            width: 900,
            padding: "0 30px",
            opacity: interpolate(frame, [10, 30], [0, 1], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
            }),
          }}
        >
          {bars.map((h, i) => (
            <div
              key={i}
              style={{
                width: 7,
                height: `${h * 100}%`,
                background:
                  i < transcript.length * 16
                    ? `linear-gradient(180deg, ${colors.gold8}, ${colors.gold6})`
                    : `linear-gradient(180deg, ${colors.ink6}, ${colors.ink5})`,
                borderRadius: 4,
                boxShadow: i < transcript.length * 16 ? `0 0 8px ${colors.gold7}40` : "none",
              }}
            />
          ))}
        </div>

        <GlassCard width={780} radius={14} delay={30}>
          <div style={{ padding: "22px 26px" }}>
            <div
              style={{
                fontSize: 12,
                letterSpacing: "0.18em",
                textTransform: "uppercase",
                color: colors.ink7,
                marginBottom: 14,
              }}
            >
              Transcript · 逐字稿
            </div>
            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              {transcript.map((line, i) => {
                const opacity = interpolate(
                  frame,
                  [50 + i * 18, 60 + i * 18, 170, 178],
                  [0, 1, 1, 0],
                  { extrapolateLeft: "clamp", extrapolateRight: "clamp" }
                );
                const x = interpolate(frame, [50 + i * 18, 65 + i * 18], [10, 0], {
                  extrapolateLeft: "clamp",
                  extrapolateRight: "clamp",
                });
                return (
                  <div
                    key={line.t}
                    style={{
                      display: "flex",
                      gap: 14,
                      opacity,
                      transform: `translateX(${x}px)`,
                    }}
                  >
                    <span
                      style={{
                        fontFamily: "'JetBrains Mono', monospace",
                        fontSize: 14,
                        color: colors.gold8,
                        padding: "2px 7px",
                        background: `${colors.gold3}99`,
                        border: `1px solid ${colors.gold6}55`,
                        borderRadius: 5,
                        height: "fit-content",
                      }}
                    >
                      {line.t}
                    </span>
                    <span style={{ fontSize: 17, color: colors.ink10, lineHeight: 1.45 }}>
                      {line.text}
                    </span>
                  </div>
                );
              })}
            </div>
          </div>
        </GlassCard>
      </AbsoluteFill>

      <Subtitle
        primary="本地 ASR 转写，音视频一键变文字"
        secondary="On-device transcription — your audio never leaves the machine"
        delay={20}
        durationInFrames={180}
      />
    </AbsoluteFill>
  );
};
