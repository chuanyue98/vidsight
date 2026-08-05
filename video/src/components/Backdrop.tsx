import React from "react";
import { AbsoluteFill, useCurrentFrame, useVideoConfig } from "remotion";
import { colors } from "../theme/colors";

export const Backdrop: React.FC<{
  drift?: number;
  bloom?: boolean;
}> = ({ drift = 1, bloom = true }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const t = frame / fps;

  const x1 = Math.sin(t * 0.08 * drift) * 6;
  const y1 = Math.cos(t * 0.06 * drift) * 4;
  const x2 = Math.cos(t * 0.05 * drift) * 8;
  const y2 = Math.sin(t * 0.07 * drift) * 5;

  return (
    <AbsoluteFill
      style={{
        background: `radial-gradient(120% 100% at 50% 40%, ${colors.ink2} 0%, ${colors.ink1} 45%, ${colors.ink0} 100%)`,
      }}
    >
      {bloom && (
        <>
          <div
            style={{
              position: "absolute",
              left: `${30 + x1}%`,
              top: `${25 + y1}%`,
              width: "55%",
              height: "55%",
              transform: "translate(-50%, -50%)",
              background: `radial-gradient(circle, ${colors.gold7}12 0%, transparent 60%)`,
              filter: "blur(60px)",
            }}
          />
          <div
            style={{
              position: "absolute",
              left: `${72 + x2}%`,
              top: `${72 + y2}%`,
              width: "48%",
              height: "48%",
              transform: "translate(-50%, -50%)",
              background: `radial-gradient(circle, ${colors.info}0e 0%, transparent 60%)`,
              filter: "blur(70px)",
            }}
          />
        </>
      )}
      <div
        style={{
          position: "absolute",
          inset: 0,
          background: `radial-gradient(100% 80% at 50% 50%, transparent 50%, ${colors.ink0}cc 100%)`,
          pointerEvents: "none",
        }}
      />
    </AbsoluteFill>
  );
};
