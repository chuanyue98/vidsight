import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame } from "remotion";
import { Backdrop } from "../components/Backdrop";
import { Chip } from "../components/Chip";
import { Grain } from "../components/Grain";
import { Subtitle } from "../components/Subtitle";
import { VidsightLogo } from "../components/VidsightLogo";
import { colors } from "../theme/colors";

export const Scene02Intro: React.FC = () => {
  const frame = useCurrentFrame();

  const y = interpolate(frame, [0, 30], [40, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  const chips = [
    "多平台",
    "本地优先",
    "AI 总结",
    "知识库",
  ];

  return (
    <AbsoluteFill>
      <Backdrop drift={0.8} />
      <Grain />

      <AbsoluteFill
        style={{
          alignItems: "center",
          justifyContent: "center",
          transform: `translateY(${y}px)`,
        }}
      >
        <VidsightLogo size={260} delay={-30} wordmark />

        <div
          style={{
            marginTop: 18,
            fontSize: 36,
            fontWeight: 600,
            letterSpacing: "-0.025em",
            color: colors.ink11,
            opacity: interpolate(frame, [20, 40], [0, 1], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
            }),
            textAlign: "center",
          }}
        >
          本地运行的多平台内容整理工具
        </div>
        <div
          style={{
            marginTop: 10,
            fontSize: 18,
            fontWeight: 400,
            letterSpacing: "0.01em",
            color: colors.ink8,
            opacity: interpolate(frame, [30, 50], [0, 1], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
            }),
            textAlign: "center",
          }}
        >
          Local AI video summarizer for cross-platform links
        </div>

        <div
          style={{
            marginTop: 38,
            display: "flex",
            gap: 12,
            flexWrap: "wrap",
            justifyContent: "center",
          }}
        >
          {chips.map((c, i) => (
            <Chip key={c} variant="gold" size="md" delay={40 + i * 6}>
              {c}
            </Chip>
          ))}
        </div>
      </AbsoluteFill>

      <Subtitle
        primary="Vidsight — 一个工具，整理全平台内容"
        secondary="B站 · 抖音 · 小红书 · 知乎 · 微信 · Twitter · YouTube"
        delay={30}
        durationInFrames={120}
      />
    </AbsoluteFill>
  );
};
