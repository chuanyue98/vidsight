import React, { useId } from "react";
import { AbsoluteFill } from "remotion";

export const Grain: React.FC<{ opacity?: number }> = ({ opacity = 0.03 }) => {
  const uid = useId().replace(/:/g, "");
  const filterId = `grain-filter-${uid}`;
  const patternId = `grain-pattern-${uid}`;

  return (
    <AbsoluteFill
      style={{
        pointerEvents: "none",
        opacity,
        mixBlendMode: "overlay",
      }}
    >
      <svg width="100%" height="100%" style={{ display: "block" }}>
        <defs>
          <filter id={filterId}>
            <feTurbulence
              type="fractalNoise"
              baseFrequency="0.9"
              numOctaves={2}
              stitchTiles="stitch"
            />
            <feColorMatrix values="0 0 0 0 0.96 0 0 0 0 0.94 0 0 0 0 0.91 0 0 0 1 0" />
          </filter>
          <pattern
            id={patternId}
            width={200}
            height={200}
            patternUnits="userSpaceOnUse"
          >
            <rect width={200} height={200} filter={`url(#${filterId})`} />
          </pattern>
        </defs>
        <rect width="100%" height="100%" fill={`url(#${patternId})`} />
      </svg>
    </AbsoluteFill>
  );
};
