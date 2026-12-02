import { config } from "@remotion/eslint-config-flat";

export default [
  ...config,
  { ignores: ["!remotion.config.ts", "!eslint.config.mjs"] },
];
