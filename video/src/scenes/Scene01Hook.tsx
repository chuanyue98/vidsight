import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame } from "remotion";
import { Backdrop } from "../components/Backdrop";
import { Grain } from "../components/Grain";
import { Subtitle } from "../components/Subtitle";
import { VidsightLogo } from "../components/VidsightLogo";
import { colors } from "../theme/colors";

export const Scene01Hook: React.FC = () => {
  const frame = useCurrentFrame();

  const scale = interpolate(frame, [0, 90], [0.92, 1.04], {
    extrapolateRight: "clamp",
  });
  const opacity = interpolate(frame, [0, 8], [0, 1], {
    extrapolateRight: "clamp",
  });

  const eyebrowOpacity = interpolate(frame, [40, 60], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  return (
    <AbsoluteFill style={{ opacity }}>
      <Backdrop drift={0.5} />
      <Grain />

      <AbsoluteFill
        style={{
          alignItems: "center",
          justifyContent: "center",
          transform: `scale(${scale})`,
        }}
      >
        <div
          style={{
            position: "absolute",
            top: "32%",
            fontSize: 16,
            fontWeight: 500,
            letterSpacing: "0.32em",
            textTransform: "uppercase",
            color: colors.gold8,
            opacity: eyebrowOpacity,
          }}
        >
          Local · AI · Knowledge
        </div>

        <VidsightLogo size={360} ambient />

        <div
          style={{
            position: "absolute",
            bottom: "26%",
            fontSize: 22,
            fontWeight: 400,
            color: colors.ink8,
            letterSpacing: "0.02em",
            opacity: eyebrowOpacity,
            textAlign: "center",
          }}
        >
          看见每一个视频的本质
        </div>
      </AbsoluteFill>

      <Subtitle
        primary="看不完的视频，找不到的重点。"
        secondary="Too many videos. Too little time."
        delay={20}
        durationInFrames={70}
      />
    </AbsoluteFill>
  );
};
