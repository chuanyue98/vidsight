import React from "react";
import { interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { colors } from "../theme/colors";
import { springs } from "../theme/motion";

export const Timestamp: React.FC<{
  value: string;
  delay?: number;
  active?: boolean;
  size?: number;
}> = ({ value, delay = 0, active = false, size = 14 }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const f = frame - delay;

  const scale = spring({ frame: f, fps, config: springs.pop });
  const opacity = interpolate(f, [0, 10], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  return (
    <span
      style={{
        display: "inline-flex",
        alignItems: "center",
        padding: "3px 8px",
        fontSize: size,
        fontFamily: "'JetBrains Mono', 'SF Mono', monospace",
        fontWeight: 500,
        letterSpacing: "0.02em",
        color: active ? colors.ink1 : colors.gold10,
        background: active ? colors.gold7 : `${colors.gold3}cc`,
        border: `1px solid ${active ? colors.gold9 : `${colors.gold6}66`}`,
        borderRadius: 5,
        transform: `scale(${scale})`,
        opacity,
        boxShadow: active ? `0 0 16px ${colors.gold7}88` : "none",
      }}
    >
      {value}
    </span>
  );
};
