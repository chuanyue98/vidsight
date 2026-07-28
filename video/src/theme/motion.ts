import { Easing } from 'remotion';

// Apple / Linear-grade motion presets. Springs are frame-based, no CSS transitions.

export const springs = {
  // Smooth, premium — Apple keynote reveal
  smooth: { damping: 200, mass: 1, stiffness: 100, overshootClamping: false },
  // Snappy UI element entrance
  snappy: { damping: 18, mass: 0.8, stiffness: 200, overshootClamping: false },
  // Gentle float — for ambient drift
  float: { damping: 30, mass: 1.2, stiffness: 60, overshootClamping: false },
  // Soft settle with slight overshoot
  settle: { damping: 24, mass: 1, stiffness: 120, overshootClamping: false },
  // Quick pop for chips/badges
  pop: { damping: 14, mass: 0.6, stiffness: 280, overshootClamping: false },
} as const;

export const easings = {
  inOut: Easing.inOut(Easing.cubic),
  out: Easing.out(Easing.cubic),
  in: Easing.in(Easing.cubic),
  // Apple-style ease — slow start, fast middle, slow end
  apple: Easing.bezier(0.16, 1, 0.3, 1),
  // Smooth deceleration
  decel: Easing.bezier(0.33, 1, 0.68, 1),
  // Acceleration
  accel: Easing.bezier(0.32, 0, 0.67, 0),
} as const;

// Standard enter/exit durations in frames
export const timing = {
  enter: 18,   // ~0.6s — slow reveal
  enterFast: 12,
  exit: 14,
  hold: 60,
  stagger: 4,    // delay between staggered items
  staggerSlow: 8,
} as const;
