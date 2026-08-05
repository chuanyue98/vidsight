import React from "react";
import { interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { colors } from "../theme/colors";
import { springs } from "../theme/motion";

export const StarButton: React.FC<{
  delay?: number;
  count?: string;
  hovered?: boolean;
}> = ({ delay = 0, count = "Star", hovered = false }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const f = frame - delay;

  const scale = spring({ frame: f, fps, config: springs.snappy });
  const opacity = interpolate(f, [0, 12], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const glowPulse = interpolate(
    Math.sin((f / fps) * 2.4),
    [-1, 1],
    [0.2, 0.5]
  );

  const glowHex = Math.round(glowPulse * 255).toString(16).padStart(2, "0");

  return (
    <div
      style={{
        display: "inline-flex",
        alignItems: "stretch",
        borderRadius: 12,
        overflow: "hidden",
        transform: `scale(${scale})`,
        opacity,
        boxShadow: `0 18px 50px -16px ${colors.gold7}${glowHex}, 0 0 0 1px ${colors.gold6}40`,
      }}
    >
      <div
        style={{
          display: "flex",
          alignItems: "center",
          gap: 10,
          padding: "14px 22px",
          background: hovered ? colors.gold7 : `${colors.gold6}f2`,
          color: colors.ink1,
          fontFamily: "Inter, system-ui, sans-serif",
          fontWeight: 600,
          fontSize: 18,
          letterSpacing: "-0.01em",
        }}
      >
        <svg width="18" height="18" viewBox="0 0 24 24" fill={colors.ink1}>
          <path d="M12 2l2.9 6.3 6.9.6-5.2 4.6 1.6 6.8L12 17.3 5.8 20.9l1.6-6.8L2.2 8.9l6.9-.6L12 2z" />
        </svg>
        {count}
      </div>
      <div
        style={{
          display: "flex",
          alignItems: "center",
          padding: "14px 18px",
          background: colors.ink2,
          color: colors.ink10,
          fontFamily: "'JetBrains Mono', monospace",
          fontWeight: 500,
          fontSize: 16,
          borderLeft: `1px solid ${colors.gold6}40`,
        }}
      >
        1.2k
      </div>
    </div>
  );
};
