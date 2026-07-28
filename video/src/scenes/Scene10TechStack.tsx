import React from "react";
import { AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { Backdrop } from "../components/Backdrop";
import { Grain } from "../components/Grain";
import { Subtitle } from "../components/Subtitle";
import { colors } from "../theme/colors";
import { springs } from "../theme/motion";

const layers = [
  { label: "Frontend", detail: "Vue 3 · Pinia · Vite", color: colors.ok, icon: "▣" },
  { label: "API", detail: "FastAPI · SSE · SQLite FTS5", color: colors.info, icon: "≡" },
  { label: "Transcribe", detail: "faster-whisper · funasr", color: colors.gold7, icon: "◉" },
  { label: "Extract", detail: "yt-dlp · platform adapters", color: colors.claude, icon: "⌖" },
  { label: "Deploy", detail: "Docker · one-command", color: colors.opencode, icon: "⬢" },
];

export const Scene10TechStack: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const orbit = Math.sin(frame * 0.015) * 1.5;

  return (
    <AbsoluteFill>
      <Backdrop drift={1.2} />
      <Grain />

      <AbsoluteFill
        style={{
          alignItems: "center",
          justifyContent: "center",
          flexDirection: "column",
          gap: 18,
          transform: `rotate(${orbit}deg)`,
        }}
      >
        <div
          style={{
            fontSize: 32,
            fontWeight: 600,
            color: colors.ink11,
            letterSpacing: "-0.025em",
            opacity: interpolate(frame, [0, 14], [0, 1], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
            }),
          }}
        >
          工程级技术栈
        </div>

        <div
          style={{
            display: "flex",
            flexDirection: "column",
            gap: 10,
            marginTop: 12,
          }}
        >
          {layers.map((layer, i) => {
            const delay = i * 10;
            const f = frame - delay;
            const scale = spring({ frame: f, fps, config: springs.snappy });
            const opacity = interpolate(f, [0, 10], [0, 1], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
            });
            const x = interpolate(f, [0, 18], [-60, 0], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
            });
            return (
              <div
                key={layer.label}
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: 16,
                  padding: "14px 24px",
                  width: 540,
                  background: colors.ink2,
                  border: `1px solid ${colors.ink4}`,
                  borderLeft: `3px solid ${layer.color}`,
                  borderRadius: 10,
                  transform: `translateX(${x}px) scale(${scale})`,
                  opacity,
                  boxShadow: `0 12px 30px -16px rgba(0,0,0,0.6), 0 0 24px -10px ${layer.color}40`,
                }}
              >
                <span
                  style={{
                    fontSize: 22,
                    color: layer.color,
                    width: 30,
                    textAlign: "center",
                  }}
                >
                  {layer.icon}
                </span>
                <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
                  <span
                    style={{
                      fontSize: 18,
                      fontWeight: 600,
                      color: colors.ink11,
                      letterSpacing: "-0.01em",
                    }}
                  >
                    {layer.label}
                  </span>
                  <span
                    style={{
                      fontSize: 13,
                      color: colors.ink8,
                      fontFamily: "'JetBrains Mono', monospace",
                      letterSpacing: "0.01em",
                    }}
                  >
                    {layer.detail}
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      </AbsoluteFill>

      <Subtitle
        primary="FastAPI · Vue 3 · Whisper · Docker 一键部署"
        secondary="Production-grade stack, one-command Docker deploy"
        delay={20}
        durationInFrames={120}
      />
    </AbsoluteFill>
  );
};
