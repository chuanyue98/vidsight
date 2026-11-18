import React, { useId } from "react";
import { interpolate, spring, useCurrentFrame, useVideoConfig, Easing } from "remotion";
import { colors } from "../theme/colors";
import { springs } from "../theme/motion";

export const VidsightLogo: React.FC<{
  size?: number;
  delay?: number;
  wordmark?: boolean;
  ambient?: boolean;
}> = ({ size = 320, delay = 0, wordmark = false, ambient = false }) => {
  const uid = useId().replace(/:/g, "");
  const bgId = `vs-bg-${uid}`;
  const goldId = `vs-gold-${uid}`;
  const glowId = `vs-glow-${uid}`;
  const shadowId = `vs-shadow-${uid}`;
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const f = frame - delay;

  const ring1Dash = interpolate(f, [0, 40], [1, 0], {
    easing: Easing.out(Easing.cubic),
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const ring2Dash = interpolate(f, [8, 48], [1, 0], {
    easing: Easing.out(Easing.cubic),
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  const playScale = spring({
    frame: f - 20,
    fps,
    config: springs.settle,
  });
  const playOpacity = interpolate(f, [18, 30], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  const glowOpacity = interpolate(
    Math.sin((f / fps) * 1.2),
    [-1, 1],
    [0.4, 0.75]
  );

  const ambientRotate = ambient
    ? interpolate(f, [0, 300], [0, 360], { extrapolateRight: "extend" })
    : 0;

  const cardOpacity = interpolate(f, [-6, 12], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  return (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        gap: size * 0.12,
      }}
    >
      <svg
        width={size}
        height={size}
        viewBox="0 0 1024 1024"
        style={{ display: "block", opacity: cardOpacity }}
      >
        <defs>
          <linearGradient id={bgId} x1="128" y1="96" x2="896" y2="928" gradientUnits="userSpaceOnUse">
            <stop offset="0" stopColor={colors.ink2} />
            <stop offset="0.55" stopColor={colors.ink0} />
            <stop offset="1" stopColor={colors.ink3} />
          </linearGradient>
          <linearGradient id={goldId} x1="288" y1="260" x2="760" y2="760" gradientUnits="userSpaceOnUse">
            <stop offset="0" stopColor={colors.gold10} />
            <stop offset="0.5" stopColor={colors.gold8} />
            <stop offset="1" stopColor={colors.gold5} />
          </linearGradient>
          <filter id={glowId} x="-40%" y="-40%" width="180%" height="180%">
            <feGaussianBlur stdDeviation="18" result="blur" />
            <feMerge>
              <feMergeNode in="blur" />
              <feMergeNode in="SourceGraphic" />
            </feMerge>
          </filter>
          <filter id={shadowId} x="-20%" y="-20%" width="140%" height="140%">
            <feDropShadow dx="0" dy="30" stdDeviation="34" floodColor="#000000" floodOpacity="0.45" />
          </filter>
        </defs>

        <rect width="1024" height="1024" rx="216" fill={`url(#${bgId})`} />

        <path
          d="M202 282c0-44 36-80 80-80h440c44 0 80 36 80 80v440c0 44-36 80-80 80H282c-44 0-80-36-80-80V282Z"
          fill={colors.ink1}
          stroke={colors.ink4}
          strokeWidth="18"
          filter={`url(#${shadowId})`}
        />

        {ambient && (
          <circle
            cx="512"
            cy="512"
            r="300"
            fill="none"
            stroke={colors.gold8}
            strokeWidth="2"
            strokeOpacity="0.18"
            strokeDasharray="8 24"
            transform={`rotate(${ambientRotate} 512 512)`}
          />
        )}

        <circle
          cx="512"
          cy="512"
          r="268"
          fill="none"
          stroke={colors.gold8}
          strokeWidth="26"
          strokeOpacity="0.16"
          strokeDasharray={2 * Math.PI * 268}
          strokeDashoffset={ring1Dash * 2 * Math.PI * 268}
          transform="rotate(-90 512 512)"
        />
        <circle
          cx="512"
          cy="512"
          r="196"
          fill="none"
          stroke={colors.gold8}
          strokeWidth="22"
          strokeOpacity="0.24"
          strokeDasharray={2 * Math.PI * 196}
          strokeDashoffset={ring2Dash * 2 * Math.PI * 196}
          transform="rotate(-90 512 512)"
        />

        <path
          d="M334 512c52-94 111-141 178-141s126 47 178 141c-52 94-111 141-178 141S386 606 334 512Z"
          fill={colors.ink1}
          stroke={colors.ink5}
          strokeWidth="18"
        />

        <circle cx="512" cy="512" r="86" fill={colors.ink2} stroke={`url(#${goldId})`} strokeWidth="22" />

        <g
          style={{
            transform: `scale(${playScale})`,
            transformOrigin: "512px 512px",
            opacity: playOpacity,
          }}
        >
          <path
            d="M486 452c0-16 18-25 31-16l88 56c13 8 13 28 0 36l-88 56c-13 9-31 0-31-16V452Z"
            fill={`url(#${goldId})`}
            filter={`url(#${glowId})`}
            style={{ opacity: glowOpacity + 0.25 }}
          />
        </g>

        <path
          d="M276 282h146M276 722h146M602 282h146M602 722h146"
          stroke={colors.gold8}
          strokeWidth="22"
          strokeLinecap="round"
          strokeOpacity="0.58"
        />
      </svg>

      {wordmark && (
        <div
          style={{
            fontFamily: "Inter, system-ui, sans-serif",
            fontWeight: 600,
            fontSize: size * 0.16,
            letterSpacing: "-0.04em",
            color: colors.ink11,
            opacity: interpolate(f, [40, 60], [0, 1], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
            }),
          }}
        >
          vidsight
        </div>
      )}
    </div>
  );
};
