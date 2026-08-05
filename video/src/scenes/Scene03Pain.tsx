import React from "react";
import { AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { Backdrop } from "../components/Backdrop";
import { Grain } from "../components/Grain";
import { Subtitle } from "../components/Subtitle";
import { colors } from "../theme/colors";
import { springs } from "../theme/motion";

const pains = [
  { icon: "⌗", title: "信息散落各平台", en: "Scattered across platforms" },
  { icon: "⚠", title: "云总结泄露隐私", en: "Cloud summarizers leak data" },
  { icon: "⏳", title: "找一句话要看完整个视频", en: "Scrubbing to find one line" },
];

const floatingPlatforms = ["B", "抖", "红", "知", "微", "X", "Y"];

export const Scene03Pain: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  return (
    <AbsoluteFill>
      <Backdrop drift={1.4} bloom={false} />
      <Grain opacity={0.04} />

      {floatingPlatforms.map((p, i) => {
        const angle = (i / floatingPlatforms.length) * Math.PI * 2;
        const cx = 50 + Math.cos(angle) * 30;
        const cy = 50 + Math.sin(angle) * 22;
        const drift = Math.sin((frame / fps) * 0.6 + i) * 12;
        const rot = Math.sin((frame / fps) * 0.4 + i * 1.3) * 8;
        const opacity = interpolate(frame, [0 + i * 4, 20 + i * 4, 180, 210], [0, 0.22, 0.22, 0], {
          extrapolateLeft: "clamp",
          extrapolateRight: "clamp",
        });
        return (
          <div
            key={p}
            style={{
              position: "absolute",
              left: `${cx}%`,
              top: `${cy}%`,
              transform: `translate(-50%, -50%) translateY(${drift}px) rotate(${rot}deg)`,
              fontSize: 120 + (i % 3) * 30,
              fontWeight: 700,
              color: colors.ink5,
              opacity,
              fontFamily: "Inter, system-ui, sans-serif",
              letterSpacing: "-0.04em",
            }}
          >
            {p}
          </div>
        );
      })}

      <AbsoluteFill
        style={{
          alignItems: "center",
          justifyContent: "center",
          flexDirection: "column",
          gap: 22,
        }}
      >
        {pains.map((p, i) => {
          const delay = i * 14;
          const f = frame - delay;
          const scale = spring({ frame: f, fps, config: springs.settle });
          const opacity = interpolate(f, [0, 12], [0, 1], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
          });
          const x = interpolate(f, [0, 20], [-40, 0], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
          });
          const exitOpacity = interpolate(frame, [180, 205], [1, 0], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
          });
          return (
            <div
              key={p.title}
              style={{
                display: "flex",
                alignItems: "center",
                gap: 22,
                padding: "20px 32px",
                background: `${colors.ink2}d9`,
                border: `1px solid ${colors.err}40`,
                borderRadius: 14,
                backdropFilter: "blur(14px)",
                WebkitBackdropFilter: "blur(14px)",
                boxShadow: `0 16px 40px -16px ${colors.err}40, inset 0 1px 0 ${colors.ink11}08`,
                transform: `translateX(${x}px) scale(${scale})`,
                opacity: opacity * exitOpacity,
                minWidth: 620,
              }}
            >
              <div
                style={{
                  fontSize: 32,
                  color: colors.err,
                  width: 44,
                  textAlign: "center",
                  fontWeight: 600,
                }}
              >
                {p.icon}
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
                <div style={{ fontSize: 24, fontWeight: 600, color: colors.ink11, letterSpacing: "-0.02em" }}>
                  {p.title}
                </div>
                <div style={{ fontSize: 14, color: colors.ink7, letterSpacing: "0.01em" }}>
                  {p.en}
                </div>
              </div>
            </div>
          );
        })}
      </AbsoluteFill>

      <Subtitle
        primary="平台割裂 · 隐私焦虑 · 检索困难"
        secondary="Fragmented · Insecure · Unsearchable"
        delay={10}
        durationInFrames={210}
      />
    </AbsoluteFill>
  );
};
