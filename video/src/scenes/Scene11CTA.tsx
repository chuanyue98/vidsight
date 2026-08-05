import React from "react";
import {
  AbsoluteFill,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
  Easing,
} from "remotion";
import { Backdrop } from "../components/Backdrop";
import { Grain } from "../components/Grain";
import { StarButton } from "../components/StarButton";
import { Subtitle } from "../components/Subtitle";
import { VidsightLogo } from "../components/VidsightLogo";
import { colors } from "../theme/colors";
import { springs } from "../theme/motion";

const TAGLINE = "Local-first · AI · Video Knowledge";
const REPO = "github.com/chuanyue98/vidsight";

export const Scene11CTA: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const push = interpolate(frame, [0, 210], [1.06, 1.0], {
    extrapolateRight: "clamp",
    easing: Easing.inOut(Easing.cubic),
  });

  const logoEnter = spring({ frame: frame - 6, fps, config: springs.settle });

  const eyebrowOpacity = interpolate(frame, [30, 48], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const taglineOpacity = interpolate(frame, [44, 62], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const taglineY = interpolate(frame, [44, 62], [10, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  const repoOpacity = interpolate(frame, [70, 86], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  const starDelay = 86;

  const ringPulse = interpolate(
    Math.sin((frame / fps) * 1.6),
    [-1, 1],
    [0.0, 0.35]
  );

  const float = Math.sin((frame / fps) * 0.8) * 4;
  return (
    <AbsoluteFill>
      <Backdrop drift={0.6} />
      <Grain />

      <AbsoluteFill
        style={{
          alignItems: "center",
          justifyContent: "center",
          flexDirection: "column",
          transform: `scale(${push}) translateY(${float}px)`,
        }}
      >
        <div
          style={{
            position: "absolute",
            top: "38%",
            left: "50%",
            width: 520,
            height: 520,
            transform: "translate(-50%, -50%)",
            background: `radial-gradient(circle, ${colors.gold7}${Math.round(ringPulse * 255).toString(16).padStart(2, "0")} 0%, transparent 62%)`,
            filter: "blur(40px)",
            pointerEvents: "none",
          }}
        />

        <div
          style={{
            transform: `scale(${logoEnter})`,
            transformOrigin: "center",
          }}
        >
          <VidsightLogo size={300} delay={6} wordmark ambient />
        </div>

        <div
          style={{
            marginTop: 28,
            fontSize: 14,
            fontWeight: 500,
            letterSpacing: "0.36em",
            textTransform: "uppercase",
            color: colors.gold8,
            opacity: eyebrowOpacity,
          }}
        >
          {TAGLINE}
        </div>

        <div
          style={{
            marginTop: 14,
            fontSize: 30,
            fontWeight: 600,
            letterSpacing: "-0.025em",
            color: colors.ink11,
            opacity: taglineOpacity,
            transform: `translateY(${taglineY}px)`,
            textAlign: "center",
          }}
        >
          看见每一个视频的本质
        </div>
        <div
          style={{
            marginTop: 26,
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            gap: 22,
          }}
        >
          <StarButton delay={starDelay} count="Star on GitHub" hovered />

          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: 8,
              opacity: repoOpacity,
              fontFamily: "'JetBrains Mono', 'SF Mono', Menlo, monospace",
              fontSize: 15,
              color: colors.ink8,
              letterSpacing: "0.01em",
            }}
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill={colors.ink8}>
              <path d="M12 .5A11.5 11.5 0 0 0 .5 12 11.5 11.5 0 0 0 8.4 23c.6.1.8-.2.8-.6v-2.2c-3.2.7-3.9-1.4-3.9-1.4-.5-1.3-1.3-1.7-1.3-1.7-1.1-.7.1-.7.1-.7 1.2.1 1.8 1.2 1.8 1.2 1 1.8 2.7 1.3 3.4 1 .1-.8.4-1.3.7-1.6-2.6-.3-5.3-1.3-5.3-5.7 0-1.3.4-2.3 1.2-3.1-.1-.3-.5-1.5.1-3.1 0 0 1-.3 3.2 1.2a11 11 0 0 1 5.8 0c2.2-1.5 3.2-1.2 3.2-1.2.6 1.6.2 2.8.1 3.1.8.8 1.2 1.8 1.2 3.1 0 4.4-2.7 5.4-5.3 5.7.4.4.8 1.1.8 2.2v3.3c0 .4.2.7.8.6A11.5 11.5 0 0 0 23.5 12 11.5 11.5 0 0 0 12 .5Z" />
            </svg>
            {REPO}
          </div>
        </div>
      </AbsoluteFill>

      <Subtitle
        primary="开源 · 本地优先 · 即刻启用"
        secondary="Open source. Local-first. Start in one command."
        delay={110}
        durationInFrames={100}
      />
    </AbsoluteFill>
  );
};