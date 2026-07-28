import React from "react";
import { interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { colors } from "../theme/colors";
import { springs } from "../theme/motion";

export const PlatformIcon: React.FC<{
  name: string;
  label: string;
  accent: string;
  delay?: number;
  size?: number;
}> = ({ name, label, accent, delay = 0, size = 120 }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const f = frame - delay;

  const scale = spring({ frame: f, fps, config: springs.settle });
  const opacity = interpolate(f, [0, 12], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const y = interpolate(f, [0, 16], [20, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  return (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        gap: 10,
        transform: `translateY(${y}px) scale(${scale})`,
        opacity,
      }}
    >
      <div
        style={{
          width: size,
          height: size,
          borderRadius: size * 0.22,
          background: `${colors.ink2}`,
          border: `1px solid ${colors.ink4}`,
          boxShadow: `0 12px 30px -10px rgba(0,0,0,0.6), inset 0 1px 0 ${colors.ink11}08, 0 0 0 1px ${accent}22`,
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          position: "relative",
          overflow: "hidden",
        }}
      >
        <div
          style={{
            position: "absolute",
            inset: 0,
            background: `radial-gradient(circle at 50% 40%, ${accent}22 0%, transparent 70%)`,
          }}
        />
        <span
          style={{
            fontFamily: "Inter, system-ui, sans-serif",
            fontWeight: 700,
            fontSize: size * 0.42,
            color: accent,
            letterSpacing: "-0.04em",
            zIndex: 1,
          }}
        >
          {name}
        </span>
      </div>
      <span
        style={{
          fontSize: size * 0.13,
          fontWeight: 500,
          color: colors.ink9,
          letterSpacing: "0.01em",
        }}
      >
        {label}
      </span>
    </div>
  );
};
