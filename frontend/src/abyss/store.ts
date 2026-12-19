// Browser storage is optional: private windows or locked-down profiles still get a working page.
export const store = {
  get(key: string): string | null {
    try { return localStorage.getItem(key); } catch { return null; }
  },
  set(key: string, value: string) {
    try { localStorage.setItem(key, value); } catch { /* The preference applies to this page only. */ }
  },
};

// Local display preferences. Motion and view also carry over to the classic interface.
export const KEYS = {
  motion: 'folio-scene-motion',        // 'on' | 'off'
  motionPreference: 'folio-motion-preference', // New interface only: auto | full | light
  view: 'folio-holdings-view',         // classic: 'cards' | 'table'; here 'table' means the list
  highlight: 'folio-holdings-highlight',
  waveConfig: 'folio-wave-config',     // JSON-encoded WaveConfig (page transition + holding tide)
  welcome: 'folio-ui-welcome',         // 'seen' after the first-visit notice
  tagGroupNames: 'folio-show-tag-group-names',
} as const;
