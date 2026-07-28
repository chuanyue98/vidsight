import React from "react";
import { interpolate, useCurrentFrame } from "remotion";
import { colors } from "../theme/colors";

export const Subtitle: React.FC<{
  primary: string;
  secondary?: string;
  delay?: number;
  durationInFrames?: number;
}> = ({ primary, secondary, delay = 0, durationInFrames = 9999 }) => {
  const frame = useCurrentFrame();
  const f = frame - delay;

  const enter = interpolate(f, [0, 14], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const exit = interpolate(f, [durationInFrames - 14, durationInFrames], [1, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const opacity = Math.min(enter, exit);

  const y = interpolate(f, [0, 16], [12, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  return (
    <div
      style={{
        position: "absolute",
        left: 0,
        right: 0,
        bottom: 64,
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        gap: 8,
        transform: `translateY(${y}px)`,
        opacity,
        pointerEvents: "none",
      }}
    >
      <div
        style={{
          padding: "10px 24px",
          background: `${colors.ink0}aa`,
          backdropFilter: "blur(12px)",
          WebkitBackdropFilter: "blur(12px)",
          border: `1px solid ${colors.ink4}`,
          borderRadius: 12,
          boxShadow: "0 8px 30px -8px rgba(0,0,0,0.6)",
        }}
      >
        <div
          style={{
            fontSize: 26,
            fontWeight: 600,
            letterSpacing: "-0.02em",
            color: colors.ink11,
            textAlign: "center",
            lineHeight: 1.25,
          }}
        >
          {primary}
        </div>
        {secondary && (
          <div
            style={{
              marginTop: 4,
              fontSize: 16,
              fontWeight: 400,
              letterSpacing: "0.01em",
              color: colors.ink8,
              textAlign: "center",
            }}
          >
            {secondary}
          </div>
        )}
      </div>
    </div>
  );
};
