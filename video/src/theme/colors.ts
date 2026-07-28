// Vidsight brand palette — extracted from web/static/vidsight-icon.svg and frontend/src/tokens.css
// Dark-first graphite canvas with champagne gold accent.

export const colors = {
  // Neutral ink (graphite)
  ink0: '#070809', // deepest
  ink1: '#0B0D11', // canvas / app background
  ink2: '#111419', // card surface
  ink3: '#171B21', // raised surface
  ink4: '#242932', // hairline border
  ink5: '#333A45', // divider
  ink6: '#4D5563', // muted icon
  ink7: '#79818D', // muted text
  ink8: '#9AA1AA', // secondary text
  ink9: '#C4CAD2', // primary text low
  ink10: '#E4E7EC', // primary text
  ink11: '#F4EFE7', // warm white — highest emphasis

  // Champagne gold accent
  gold1: '#15110A',
  gold2: '#201A0F',
  gold3: '#392E18',
  gold4: '#564321',
  gold5: '#7E602E',
  gold6: '#A9823F',
  gold7: '#C59B5B', // hero
  gold8: '#D7B26D', // hi
  gold9: '#E6C98F',
  gold10: '#F2DEB4', // lightest

  // Engine palette (desaturated ~30%)
  claude: '#D98A6A',
  gemini: '#7DA3D9',
  opencode: '#B0A1D9',
  codex: '#7FB89A',

  // Semantic
  ok: '#7FB89A',
  warn: '#E0A340',
  err: '#DB7A6A',
  info: '#7DA3D9',

  // Platform accents (subtle)
  bilibili: '#FB7299',
  douyin: '#7DA3D9',
  xiaohongshu: '#E07070',
  zhihu: '#7DA3D9',
  wechat: '#7FB89A',
  twitter: '#E4E7EC',
  youtube: '#DB7A6A',
} as const;

export type ColorKey = keyof typeof colors;
