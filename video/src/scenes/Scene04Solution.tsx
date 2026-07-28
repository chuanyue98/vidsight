import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame } from "remotion";
import { Backdrop } from "../components/Backdrop";
import { GlassCard } from "../components/GlassCard";
import { Grain } from "../components/Grain";
import { Subtitle } from "../components/Subtitle";
import { colors } from "../theme/colors";

const url = "bilibili.com/video/BV1xV411r7mV";
const typedChars = 28;

export const Scene04Solution: React.FC = () => {
  const frame = useCurrentFrame();

  const charCount = Math.min(
    typedChars,
    Math.floor(interpolate(frame, [20, 70], [0, typedChars], {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
    }))
  );
  const typed = url.slice(0, charCount);

  const entered = frame > 75;
  const progressOpacity = interpolate(frame, [80, 95], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  const caretVisible = Math.floor(frame / 15) % 2 === 0;

  const cardScale = interpolate(frame, [0, 18], [0.94, 1], {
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
          gap: 36,
        }}
      >
        <div style={{ transform: `scale(${cardScale})` }}>
          <GlassCard width={760} radius={16} accent delay={0}>
            <div style={{ padding: "20px 24px" }}>
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: 8,
                  marginBottom: 18,
                }}
              >
                <span style={{ width: 11, height: 11, borderRadius: "50%", background: colors.err }} />
                <span style={{ width: 11, height: 11, borderRadius: "50%", background: colors.warn }} />
                <span style={{ width: 11, height: 11, borderRadius: "50%", background: colors.ok }} />
                <span
                  style={{
                    marginLeft: 14,
                    fontSize: 13,
                    color: colors.ink8,
                    fontFamily: "'JetBrains Mono', monospace",
                  }}
                >
                  vidsight · workbench
                </span>
              </div>

              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: 12,
                  padding: "16px 20px",
                  background: colors.ink1,
                  border: `1px solid ${colors.ink4}`,
                  borderRadius: 10,
                }}
              >
                <span style={{ color: colors.gold7, fontSize: 18 }}>⌖</span>
                <span
                  style={{
                    fontFamily: "'JetBrains Mono', monospace",
                    fontSize: 19,
                    color: entered ? colors.ink8 : colors.ink11,
                    letterSpacing: "0.01em",
                    flex: 1,
                  }}
                >
                  {typed}
                  {!entered && caretVisible && (
                    <span style={{ color: colors.gold7, marginLeft: 1 }}>|</span>
                  )}
                </span>
                {entered && (
                  <span
                    style={{
                      padding: "4px 12px",
                      fontSize: 12,
                      fontWeight: 600,
                      color: colors.ink1,
                      background: colors.gold7,
                      borderRadius: 6,
                      letterSpacing: "0.04em",
                      opacity: progressOpacity,
                    }}
                  >
                    ⏎ 分析
                  </span>
                )}
              </div>

              {entered && (
                <div
                  style={{
                    marginTop: 16,
                    display: "flex",
                    flexDirection: "column",
                    gap: 8,
                    opacity: progressOpacity,
                  }}
                >
                  {[
                    { label: "解析链接", done: frame > 90 },
                    { label: "转写音频", done: frame > 110 },
                    { label: "AI 生成总结", done: frame > 130 },
                  ].map((step) => (
                    <div
                      key={step.label}
                      style={{
                        display: "flex",
                        alignItems: "center",
                        gap: 10,
                        fontSize: 14,
                        color: step.done ? colors.ink9 : colors.ink7,
                      }}
                    >
                      <span
                        style={{
                          width: 14,
                          height: 14,
                          borderRadius: "50%",
                          border: `1.5px solid ${step.done ? colors.ok : colors.ink5}`,
                          background: step.done ? colors.ok : "transparent",
                          display: "inline-flex",
                          alignItems: "center",
                          justifyContent: "center",
                          fontSize: 9,
                          color: colors.ink1,
                          fontWeight: 700,
                        }}
                      >
                        {step.done ? "✓" : ""}
                      </span>
                      <span style={{ fontFamily: "'JetBrains Mono', monospace" }}>{step.label}</span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </GlassCard>
        </div>
      </AbsoluteFill>

      <Subtitle
        primary="粘一个链接，就够了。"
        secondary="One link. Done."
        delay={20}
        durationInFrames={150}
      />
    </AbsoluteFill>
  );
};
