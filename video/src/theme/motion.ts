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
