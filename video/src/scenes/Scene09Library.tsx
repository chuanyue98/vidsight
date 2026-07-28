import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame } from "remotion";
import { Backdrop } from "../components/Backdrop";
import { Chip } from "../components/Chip";
import { GlassCard } from "../components/GlassCard";
import { Grain } from "../components/Grain";
import { Subtitle } from "../components/Subtitle";
import { colors } from "../theme/colors";

const libraryCards = [
  { platform: "B", title: "Transformer 架构详解", duration: "23:14", accent: colors.bilibili },
  { platform: "红", title: "10 分钟搞懂向量数据库", duration: "08:42", accent: colors.xiaohongshu },
  { platform: "抖", title: "AI Agent 实战 demo", duration: "05:18", accent: colors.douyin },
  { platform: "Y", title: "Building a Video Summarizer", duration: "31:09", accent: colors.youtube },
  { platform: "知", title: "如何高效阅读论文", duration: "12:55", accent: colors.zhihu },
  { platform: "微", title: "公众号深度长文合集", duration: "—", accent: colors.wechat },
];

const syncTargets = [
  { name: "Notion", color: colors.ink11 },
  { name: "Obsidian", color: colors.opencode },
  { name: "飞书", color: colors.info },
];

export const Scene09Library: React.FC = () => {
  const frame = useCurrentFrame();

  const query = "transformer".slice(0, Math.min(11, Math.floor(interpolate(frame, [10, 45], [0, 11], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  }))));

  const filterActive = frame > 50;

  const syncPulse = (i: number) =>
    interpolate(
      Math.sin((frame / 30) * 1.4 + i * 0.8),
      [-1, 1],
      [0.5, 1]
    );

  return (
    <AbsoluteFill>
      <Backdrop drift={0.9} />
      <Grain />

      <AbsoluteFill
        style={{
          alignItems: "center",
          justifyContent: "center",
          flexDirection: "column",
          gap: 24,
        }}
      >
        <GlassCard width={560} radius={12} delay={0} variant="ghost">
          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: 12,
              padding: "14px 18px",
            }}
          >
            <span style={{ color: colors.gold7, fontSize: 18 }}>⌕</span>
            <span
              style={{
                fontFamily: "'JetBrains Mono', monospace",
                fontSize: 17,
                color: colors.ink11,
                flex: 1,
              }}
            >
              {query}
              {Math.floor(frame / 15) % 2 === 0 && query.length < 11 && (
                <span style={{ color: colors.gold7 }}>|</span>
              )}
            </span>
            <Chip variant="ghost" size="sm" mono delay={5}>FTS5</Chip>
          </div>
        </GlassCard>

        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(3, 280px)",
            gap: 16,
            width: 880,
          }}
        >
          {libraryCards.map((card, i) => {
            const matches = card.title.toLowerCase().includes(query.toLowerCase()) && query.length > 0;
            const dim = filterActive && query.length > 0 && !matches ? 0.25 : 1;
            const reveal = interpolate(frame, [10 + i * 4, 22 + i * 4], [0, 1], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
            });
            const y = interpolate(frame, [10 + i * 4, 24 + i * 4], [16, 0], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
            });
            return (
              <div
                key={card.title}
                style={{
                  opacity: reveal * dim,
                  transform: `translateY(${y}px)`,
                }}
              >
                <GlassCard width={280} radius={12} delay={0} variant="flat">
                  <div style={{ padding: 16 }}>
                    <div
                      style={{
                        display: "flex",
                        gap: 10,
                        alignItems: "center",
                        marginBottom: 12,
                      }}
                    >
                      <span
                        style={{
                          width: 26,
                          height: 26,
                          borderRadius: 6,
                          background: `${card.accent}22`,
                          color: card.accent,
                          display: "flex",
                          alignItems: "center",
                          justifyContent: "center",
                          fontWeight: 700,
                          fontSize: 14,
                        }}
                      >
                        {card.platform}
                      </span>
                      <span
                        style={{
                          fontSize: 11,
                          fontFamily: "'JetBrains Mono', monospace",
                          color: colors.ink7,
                        }}
                      >
                        {card.duration}
                      </span>
                    </div>
                    <div
                      style={{
                        fontSize: 14,
                        fontWeight: 500,
                        color: colors.ink10,
                        lineHeight: 1.4,
                        letterSpacing: "-0.01em",
                      }}
                    >
                      {card.title}
                    </div>
                  </div>
                </GlassCard>
              </div>
            );
          })}
        </div>

        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: 14,
            marginTop: 8,
            opacity: interpolate(frame, [60, 80], [0, 1], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
            }),
          }}
        >
          <span style={{ fontSize: 13, color: colors.ink8 }}>同步到</span>
          {syncTargets.map((s, i) => (
            <div
              key={s.name}
              style={{
                display: "flex",
                alignItems: "center",
                gap: 8,
                padding: "8px 14px",
                background: colors.ink2,
                border: `1px solid ${colors.ink4}`,
                borderRadius: 8,
                fontSize: 13,
                color: colors.ink10,
                opacity: syncPulse(i),
              }}
            >
              <span
                style={{
                  width: 8,
                  height: 8,
                  borderRadius: "50%",
                  background: s.color,
                  boxShadow: `0 0 6px ${s.color}`,
                }}
              />
              {s.name}
            </div>
          ))}
        </div>
      </AbsoluteFill>

      <Subtitle
        primary="本地归档 · 全局搜索 · 同步笔记"
        secondary="Archive · Search (FTS5) · Sync to Notion / Obsidian / Feishu"
        delay={20}
        durationInFrames={180}
      />
    </AbsoluteFill>
  );
};
