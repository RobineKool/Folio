// Which interface opens: the new one (default) or the classic one. Both read the same local data.
// `?ui=classic` or `?ui=new` switches and is remembered, so a broken new interface can always be bypassed.
export type UiChoice = 'new' | 'classic';

const KEY = 'folio-ui';
const FALLBACK = 'folio-ui-fallback';

function remember(choice: UiChoice) {
  try { localStorage.setItem(KEY, choice); } catch { /* The choice still applies to this page. */ }
}

export function readUiChoice(): UiChoice {
  const url = new URL(location.href);
  const asked = url.searchParams.get('ui');
  if (asked === 'classic' || asked === 'new') {
    remember(asked);
    url.searchParams.delete('ui');
    history.replaceState(history.state, '', url.toString());
    return asked;
  }
  try {
    // Set for one load when the new interface could not start; the saved choice stays untouched.
    if (sessionStorage.getItem(FALLBACK)) { sessionStorage.removeItem(FALLBACK); return 'classic'; }
    return localStorage.getItem(KEY) === 'classic' ? 'classic' : 'new';
  } catch {
    return 'new';
  }
}

/** Remember the choice and reload into that interface. */
export function switchUi(choice: UiChoice) {
  remember(choice);
  const url = new URL(location.href);
  url.searchParams.set('ui', choice);
  url.hash = '';
  if (url.toString() === location.href) location.reload();
  else location.replace(url.toString());
}

/** Open the classic interface for this load only, after the new one failed to start. */
export function fallBackOnce() {
  try {
    sessionStorage.setItem(FALLBACK, '1');
    location.reload();
  } catch {
    // A URL choice still works when browser storage is blocked; retrying the new chunk would loop.
    const url = new URL(location.href);
    url.searchParams.set('ui', 'classic');
    location.replace(url.toString());
  }
}
