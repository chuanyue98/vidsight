import React from "react";
import {
  AbsoluteFill,
  Composition,
  interpolate,
  Sequence,
  useCurrentFrame,
} from "remotion";
import { Scene01Hook } from "./scenes/Scene01Hook";
import { Scene02Intro } from "./scenes/Scene02Intro";
import { Scene03Pain } from "./scenes/Scene03Pain";
import { Scene04Solution } from "./scenes/Scene04Solution";
import { Scene05Platforms } from "./scenes/Scene05Platforms";
import { Scene06ASR } from "./scenes/Scene06ASR";
import { Scene07Summary } from "./scenes/Scene07Summary";
import { Scene08CloseReading } from "./scenes/Scene08CloseReading";
import { Scene09Library } from "./scenes/Scene09Library";
import { Scene10TechStack } from "./scenes/Scene10TechStack";
import { Scene11CTA } from "./scenes/Scene11CTA";

const FPS = 30;
const CROSSFADE = 12;

const SCENES: Array<{ Comp: React.FC; duration: number }> = [
  { Comp: Scene01Hook, duration: 150 },
  { Comp: Scene02Intro, duration: 180 },
  { Comp: Scene03Pain, duration: 180 },
  { Comp: Scene04Solution, duration: 180 },
  { Comp: Scene05Platforms, duration: 150 },
  { Comp: Scene06ASR, duration: 180 },
  { Comp: Scene07Summary, duration: 210 },
  { Comp: Scene08CloseReading, duration: 180 },
  { Comp: Scene09Library, duration: 180 },
  { Comp: Scene10TechStack, duration: 180 },
  { Comp: Scene11CTA, duration: 210 },
];

const placements = SCENES.reduce<Array<{ from: number; duration: number }>>(
  (acc, scene, i) => {
    const prev = acc[i - 1];
    const from = i === 0 ? 0 : prev.from + prev.duration - CROSSFADE;
    acc.push({ from, duration: scene.duration });
    return acc;
  },
  [],
);

const totalDuration =
  placements[placements.length - 1].from +
  placements[placements.length - 1].duration;
const Crossfade: React.FC<{
  children: React.ReactNode;
  durationInFrames: number;
  fadeIn: boolean;
  fadeOut: boolean;
}> = ({ children, durationInFrames, fadeIn, fadeOut }) => {
  const frame = useCurrentFrame();
  const inOpacity = interpolate(frame, [0, CROSSFADE], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const outOpacity = interpolate(
    frame,
    [durationInFrames - CROSSFADE, durationInFrames],
    [1, 0],
    { extrapolateLeft: "clamp", extrapolateRight: "clamp" },
  );
  const opacity = Math.min(fadeIn ? inOpacity : 1, fadeOut ? outOpacity : 1);
  return <AbsoluteFill style={{ opacity }}>{children}</AbsoluteFill>;
};

const VidsightVideo: React.FC = () => {
  return (
    <AbsoluteFill style={{ backgroundColor: "#070809" }}>
      <AbsoluteFill
        style={{ transform: "scale(1.5)", transformOrigin: "top left" }}
      >
        {SCENES.map(({ Comp }, i) => {
          const { from, duration } = placements[i];
          const isFirst = i === 0;
          return (
            <Sequence
              key={i}
              from={from}
              durationInFrames={duration}
              style={{
                translate: "-609.5px -265.1px",
              }}
            >
              <Crossfade
                durationInFrames={duration}
                fadeIn={!isFirst}
                fadeOut={true}
              >
                <Comp />
              </Crossfade>
            </Sequence>
          );
        })}
      </AbsoluteFill>
    </AbsoluteFill>
  );
};

export const MyComposition: React.FC = () => {
  return (
    <Composition
      id="Vidsight"
      component={VidsightVideo}
      durationInFrames={totalDuration}
      fps={FPS}
      width={1920}
      height={1080}
    />
  );
};
