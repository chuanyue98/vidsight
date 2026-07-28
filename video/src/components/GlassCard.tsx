import React from "react";
import { interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { colors } from "../theme/colors";
import { springs } from "../theme/motion";

type Variant = "flat" | "raised" | "ghost";

export const GlassCard: React.FC<{
  children: React.ReactNode;
  width?: number | string;
  height?: number | string;
  radius?: number;
  variant?: Variant;
  accent?: boolean;
  delay?: number;
  style?: React.CSSProperties;
}> = ({
  children,
  width = "auto",
  height = "auto",
  radius = 18,
  variant = "raised",
  accent = false,
  delay = 0,
  style,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const f = frame - delay;

  const scale = spring({ frame: f, fps, config: springs.settle });
  const opacity = interpolate(f, [0, 14], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  const bg =
    variant === "ghost"
      ? "rgba(17, 20, 25, 0.45)"
      : variant === "flat"
      ? colors.ink2
      : colors.ink3;

  const border = accent
    ? `1px solid ${colors.gold7}40`
    : `1px solid ${colors.ink4}`;

  return (
    <div
      style={{
        width,
        height,
        background: bg,
        border,
        borderRadius: radius,
        backdropFilter: "blur(18px) saturate(140%)",
        WebkitBackdropFilter: "blur(18px) saturate(140%)",
        boxShadow: accent
          ? `0 24px 60px -20px rgba(0,0,0,0.6), 0 0 0 1px ${colors.gold7}10, inset 0 1px 0 ${colors.gold9}14`
          : `0 24px 60px -20px rgba(0,0,0,0.55), inset 0 1px 0 ${colors.ink11}08`,
        transform: `scale(${scale})`,
        opacity,
        position: "relative",
        overflow: "hidden",
        ...style,
      }}
    >
      <div
        style={{
          position: "absolute",
          inset: 0,
          background: `linear-gradient(180deg, ${colors.ink11}06 0%, transparent 30%)`,
          pointerEvents: "none",
        }}
      />
      {children}
    </div>
  );
};
