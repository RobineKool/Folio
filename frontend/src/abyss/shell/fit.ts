import {useLayoutEffect} from 'react';

// The new interface is one fixed composition (designed at 1440×900), so it scales like a game HUD
// instead of reflowing. Smaller windows: the command column fits the height (it needs about 760px)
// and the stage fits the width that is left (about 960px). Bigger windows: everything grows together,
// limited by the height so the status screen still fits; the stylesheet caps the stage width.
// Below 1100px wide the layout switches to the compact one (shell.css), which does not scale.
export function useScreenFit() {
  useLayoutEffect(() => {
    const fit = () => {
      const {clientWidth: w, clientHeight: h} = document.documentElement;
      const root = document.documentElement;
      const compact = w < 1100;
      root.classList.toggle('is-compact', compact);
      const up = Math.min(1.35, w / 1440, h / 900);
      let cz = up, sz = up;
      if (compact) { cz = 1; sz = 1; }
      else if (up <= 1) {
        cz = Math.max(0.6, Math.min(1, h / 760));
        sz = Math.max(0.6, Math.min(1, (w - 480 * cz) / 960));
      }
      root.style.setProperty('--cz', cz.toFixed(3));
      root.style.setProperty('--sz', sz.toFixed(3));
      root.style.setProperty('--uz', compact ? '1' : Math.max(1, up).toFixed(3));
    };
    fit();
    addEventListener('resize', fit);
    return () => removeEventListener('resize', fit);
  }, []);
}
