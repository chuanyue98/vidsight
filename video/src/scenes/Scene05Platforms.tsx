import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame } from "remotion";
import { Backdrop } from "../components/Backdrop";
import { GlassCard } from "../components/GlassCard";
import { Grain } from "../components/Grain";
import { PlatformIcon } from "../components/PlatformIcon";
import { Subtitle } from "../components/Subtitle";
import { colors } from "../theme/colors";

const platforms = [
  { name: "B", label: "Bilibili", accent: colors.bilibili },
  { name: "抖", label: "Douyin", accent: colors.douyin },
  { name: "红", label: "Xiaohongshu", accent: colors.xiaohongshu },
  { name: "知", label: "Zhihu", accent: colors.zhihu },
  { name: "微", label: "WeChat", accent: colors.wechat },
  { name: "X", label: "Twitter", accent: colors.twitter },
  { name: "Y", label: "YouTube", accent: colors.youtube },
];

export const Scene05Platforms: React.FC = () => {
  const frame = useCurrentFrame();

  const driftX = Math.sin(frame * 0.02) * 6;
  const driftY = Math.cos(frame * 0.018) * 4;

  const headOpacity = interpolate(frame, [0, 14], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  return (
    <AbsoluteFill>
      <Backdrop drift={1.1} />
      <Grain />

      <AbsoluteFill
        style={{
          alignItems: "center",
          justifyContent: "center",
          flexDirection: "column",
          gap: 56,
          transform: `translate(${driftX}px, ${driftY}px)`,
        }}
      >
        <div
          style={{
            textAlign: "center",
            opacity: headOpacity,
          }}
        >
          <div
            style={{
              fontSize: 44,
              fontWeight: 600,
              letterSpacing: "-0.025em",
              color: colors.ink11,
            }}
          >
            一个工具，全平台覆盖
          </div>
          <div
            style={{
              marginTop: 8,
              fontSize: 18,
              color: colors.ink8,
              letterSpacing: "0.01em",
            }}
          >
            7+ platforms · one workbench
          </div>
        </div>

        <div
          style={{
            display: "flex",
            gap: 28,
            flexWrap: "wrap",
            justifyContent: "center",
            maxWidth: 1200,
          }}
        >
          {platforms.map((p, i) => (
            <PlatformIcon
              key={p.label}
              name={p.name}
              label={p.label}
              accent={p.accent}
              size={120}
              delay={10 + i * 7}
            />
          ))}
        </div>

        <GlassCard width={560} radius={14} delay={70} variant="ghost">
          <div
            style={{
              padding: "16px 22px",
              display: "flex",
              alignItems: "center",
              gap: 14,
              fontSize: 15,
              color: colors.ink9,
            }}
          >
            <span style={{ color: colors.gold7, fontSize: 18 }}>＋</span>
            <span>
              也支持{" "}
              <span style={{ fontFamily: "'JetBrains Mono', monospace", color: colors.ink11 }}>
                yt-dlp
              </span>{" "}
              可解析的任意公开视频链接
            </span>
          </div>
        </GlassCard>
      </AbsoluteFill>

      <Subtitle
        primary="B站 · 抖音 · 小红书 · 知乎 · 微信 · Twitter · YouTube"
        secondary="Plus any yt-dlp-compatible public video link"
        delay={20}
        durationInFrames={220}
      />
    </AbsoluteFill>
  );
};
