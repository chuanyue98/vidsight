import React from "react";
import { AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { Backdrop } from "../components/Backdrop";
import { GlassCard } from "../components/GlassCard";
import { Grain } from "../components/Grain";
import { Subtitle } from "../components/Subtitle";
import { Timestamp } from "../components/Timestamp";
import { colors } from "../theme/colors";
import { springs } from "../theme/motion";

const summaryPoints = [
  { t: "00:42", text: "本地运行，零云端依赖，链接与 Cookie 不出本机" },
  { t: "01:18", text: "支持 B站/抖音/小红书 等 7+ 平台，单一工具统一处理" },
  { t: "02:05", text: "AI 总结带真实时间戳，点击秒跳原视频对应位置" },
  { t: "03:21", text: "本地归档 + SQLite FTS5 全文搜索，构建个人知识库" },
];

function secondsForT(t: string): number {
  const [m, s] = t.split(":").map(Number);
  return m * 60 + s;
}
function formatTime(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

export const Scene07Summary: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const activeIdx = Math.min(3, Math.floor(frame / 35));
  const totalDuration = 240;
  const targetSec = secondsForT(summaryPoints[activeIdx].t);
  const progressSec = interpolate(frame, [30, 210], [0, targetSec], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const progressPct = (progressSec / totalDuration) * 100;

  return (
    <AbsoluteFill>
      <Backdrop drift={1.0} />
      <Grain />

      <AbsoluteFill
        style={{
          alignItems: "center",
          justifyContent: "center",
          flexDirection: "column",
          gap: 24,
        }}
      >
        <div style={{ display: "flex", gap: 18 }}>
          <GlassCard width={620} radius={16} accent delay={0}>
            <div style={{ padding: "24px 28px" }}>
              <div
                style={{
                  fontSize: 12,
                  letterSpacing: "0.18em",
                  textTransform: "uppercase",
                  color: colors.gold8,
                  marginBottom: 8,
                }}
              >
                AI Summary · 结构化总结
              </div>
              <div
                style={{
                  fontSize: 22,
                  fontWeight: 600,
                  color: colors.ink11,
                  letterSpacing: "-0.02em",
                  marginBottom: 18,
                }}
              >
                本地优先的视频知识整理
              </div>

              <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
                {summaryPoints.map((p, i) => {
                  const isActive = i === activeIdx;
                  const reveal = interpolate(
                    frame,
                    [10 + i * 12, 22 + i * 12],
                    [0, 1],
                    { extrapolateLeft: "clamp", extrapolateRight: "clamp" }
                  );
                  return (
                    <div
                      key={p.t}
                      style={{
                        display: "flex",
                        gap: 12,
                        alignItems: "flex-start",
                        opacity: reveal,
                        transform: `translateX(${interpolate(
                          frame,
                          [10 + i * 12, 24 + i * 12],
                          [-12, 0],
                          { extrapolateLeft: "clamp", extrapolateRight: "clamp" }
                        )}px)`,
                      }}
                    >
                      <span
                        style={{
                          marginTop: 2,
                          width: 6,
                          height: 6,
                          borderRadius: "50%",
                          background: isActive ? colors.gold7 : colors.ink6,
                          boxShadow: isActive ? `0 0 10px ${colors.gold7}` : "none",
                          flexShrink: 0,
                        }}
                      />
                      <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                        <Timestamp value={p.t} active={isActive} delay={12 + i * 12} />
                        <span
                          style={{
                            fontSize: 15,
                            lineHeight: 1.45,
                            color: isActive ? colors.ink11 : colors.ink9,
                          }}
                        >
                          {p.text}
                        </span>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          </GlassCard>

          <div style={{ display: "flex", flexDirection: "column", gap: 14, width: 380 }}>
            <GlassCard width={380} height={214} radius={14} delay={20} variant="flat">
              <div
                style={{
                  width: "100%",
                  height: "100%",
                  background: `radial-gradient(circle at 50% 50%, ${colors.ink3} 0%, ${colors.ink0} 100%)`,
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
                    borderLeft: `26px solid ${colors.gold7}`,
                    borderTop: `16px solid transparent`,
                    borderBottom: `16px solid transparent`,
                    filter: `drop-shadow(0 0 12px ${colors.gold7}88)`,
                    transform: `scale(${spring({
                      frame: frame - 30,
                      fps,
                      config: springs.pop,
                    })})`,
                  }}
                />
                <div
                  style={{
                    position: "absolute",
                    top: 12,
                    left: 14,
                    fontSize: 12,
                    fontFamily: "'JetBrains Mono', monospace",
                    color: colors.ink8,
                    background: `${colors.ink0}cc`,
                    padding: "3px 8px",
                    borderRadius: 4,
                  }}
                >
                  ● REC
                </div>
              </div>
            </GlassCard>

            <div
              style={{
                width: 380,
                padding: "14px 14px",
                background: colors.ink2,
                border: `1px solid ${colors.ink4}`,
                borderRadius: 12,
              }}
            >
              <div
                style={{
                  position: "relative",
                  height: 6,
                  background: colors.ink4,
                  borderRadius: 3,
                  marginBottom: 10,
                }}
              >
                {summaryPoints.map((p, i) => {
                  const sec = secondsForT(p.t);
                  const pct = (sec / totalDuration) * 100;
                  const isActive = i === activeIdx;
                  return (
                    <div
                      key={p.t}
                      style={{
                        position: "absolute",
                        left: `${pct}%`,
                        top: -3,
                        width: 12,
                        height: 12,
                        borderRadius: "50%",
                        background: isActive ? colors.gold7 : colors.gold6,
                        border: `2px solid ${colors.ink1}`,
                        transform: "translateX(-50%)",
                        boxShadow: isActive ? `0 0 12px ${colors.gold7}` : "none",
                        opacity: interpolate(frame, [30 + i * 12, 40 + i * 12], [0, 1], {
                          extrapolateLeft: "clamp",
                          extrapolateRight: "clamp",
                        }),
                      }}
                    />
                  );
                })}
                <div
                  style={{
                    position: "absolute",
                    left: 0,
                    top: 0,
                    height: "100%",
                    width: `${progressPct}%`,
                    background: `linear-gradient(90deg, ${colors.gold6}, ${colors.gold8})`,
                    borderRadius: 3,
                  }}
                />
                <div
                  style={{
                    position: "absolute",
                    left: `${progressPct}%`,
                    top: -4,
                    width: 14,
                    height: 14,
                    borderRadius: "50%",
                    background: colors.ink11,
                    border: `2px solid ${colors.gold7}`,
                    transform: "translateX(-50%)",
                    boxShadow: `0 0 10px ${colors.gold7}aa`,
                  }}
                />
              </div>
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  fontFamily: "'JetBrains Mono', monospace",
                  fontSize: 12,
                  color: colors.ink8,
                }}
              >
                <span>{formatTime(progressSec)}</span>
                <span>04:00</span>
              </div>
            </div>

            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: 8,
                fontSize: 13,
                color: colors.ink8,
                opacity: interpolate(frame, [60, 80], [0, 1], {
                  extrapolateLeft: "clamp",
                  extrapolateRight: "clamp",
                }),
              }}
            >
              <span style={{ color: colors.gold7 }}>→</span>
              点击 [mm:ss] 跳转播放器对应位置
            </div>
          </div>
        </div>
      </AbsoluteFill>

      <Subtitle
        primary="AI 总结带真实时间戳，点一下就跳到原视频"
        secondary="Click [mm:ss]. Jump straight to the source."
        delay={20}
        durationInFrames={210}
      />
    </AbsoluteFill>
  );
};
