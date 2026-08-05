import React from "react";
import { interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { colors } from "../theme/colors";
import { springs } from "../theme/motion";

type Variant = "default" | "gold" | "outline" | "ghost" | "danger" | "ok";

const palette: Record<Variant, { fg: string; bg: string; border: string }> = {
  default: { fg: colors.ink10, bg: `${colors.ink4}cc`, border: colors.ink5 },
  gold: { fg: colors.gold10, bg: `${colors.gold3}cc`, border: `${colors.gold6}80` },
  outline: { fg: colors.ink10, bg: "transparent", border: colors.ink5 },
  ghost: { fg: colors.ink8, bg: `${colors.ink3}80`, border: "transparent" },
  danger: { fg: colors.err, bg: `${colors.err}1a`, border: `${colors.err}55` },
  ok: { fg: colors.ok, bg: `${colors.ok}1a`, border: `${colors.ok}55` },
};

export const Chip: React.FC<{
  children: React.ReactNode;
  variant?: Variant;
  size?: "sm" | "md" | "lg";
  delay?: number;
  style?: React.CSSProperties;
  mono?: boolean;
}> = ({ children, variant = "default", size = "md", delay = 0, style, mono = false }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const f = frame - delay;

  const scale = spring({ frame: f, fps, config: springs.pop });
  const opacity = interpolate(f, [0, 10], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const y = interpolate(f, [0, 12], [6, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  const c = palette[variant];
  const sizing =
    size === "sm"
      ? { padding: "4px 10px", fontSize: 13, radius: 6 }
      : size === "lg"
      ? { padding: "9px 20px", fontSize: 18, radius: 10 }
      : { padding: "6px 14px", fontSize: 14, radius: 8 };

  return (
    <span
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: 6,
        padding: sizing.padding,
        fontSize: sizing.fontSize,
        fontFamily: mono ? "'JetBrains Mono', monospace" : "Inter, system-ui, sans-serif",
        fontWeight: 500,
        letterSpacing: mono ? "0.02em" : "-0.01em",
        color: c.fg,
        background: c.bg,
        border: `1px solid ${c.border}`,
        borderRadius: sizing.radius,
        transform: `translateY(${y}px) scale(${scale})`,
        opacity,
        whiteSpace: "nowrap",
        ...style,
      }}
    >
      {children}
    </span>
  );
};
