// Pages live in the address (#sync …), so a refresh stays on the page and Back works.
// An intent carries "where to land" across pages, e.g. a warning that opens one task's records.
import {createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode} from 'react';
import {PAGES, type Page} from '../types';
import {useMotion} from '../motion';

export type Intent =
  | {kind: 'records'; source?: string}
  | {kind: 'task'; source?: string}
  | {kind: 'holding'; id: string; cost?: boolean}
  | {kind: 'tag'; id: string}
  | {kind: 'section'; id: string};

export type TransitionInterceptor = (from: Page, to: Page, commit: () => void) => void;

type Nav = {
  page: Page;
  pendingPage: Page | null;
  leaving: Page | null;
  visits: number;
  intent: Intent | null;
  go: (page: Page, intent?: Intent) => void;
  done: () => void;
  registerTransition: (interceptor: TransitionInterceptor | null) => void;
};
const NavContext = createContext<Nav | null>(null);
export function useNav() {
  const nav = useContext(NavContext);
  if (!nav) throw new Error('useNav outside NavProvider');
  return nav;
}

const fromHash = (): Page => {
  const key = location.hash.slice(1) as Page;
  return PAGES.includes(key) ? key : 'overview';
};

export function NavProvider({children}: {children: ReactNode}) {
  const {moving} = useMotion();
  const [page, setPage] = useState<Page>(fromHash);
  const [pendingPage, setPendingPage] = useState<Page | null>(null);
  const [leaving, setLeaving] = useState<Page | null>(null);
  const [visits, setVisits] = useState(0);
  const [intent, setIntent] = useState<Intent | null>(null);
  const pageRef = useRef(page);
  pageRef.current = page;
  const pendingRef = useRef<Page | null>(pendingPage);
  pendingRef.current = pendingPage;
  const interceptorRef = useRef<TransitionInterceptor | null>(null);
  const timer = useRef(0);

  const show = useCallback((next: Page, nextIntent?: Intent | null) => {
    if (next === pageRef.current && !pendingRef.current) return;
    const commit = () => {
      pendingRef.current = null;
      setPendingPage(null);
      window.clearTimeout(timer.current);
      if (next === pageRef.current) {
        if (nextIntent !== undefined) setIntent(nextIntent);
        return;
      }
      setLeaving(pageRef.current);
      setPage(next);
      if (nextIntent !== undefined) setIntent(nextIntent);
      setVisits((n) => n + 1);
      window.scrollTo({top: 0, behavior: 'instant'});
      timer.current = window.setTimeout(() => setLeaving(null), moving ? 300 : 0);
    };
    if (moving && interceptorRef.current) {
      pendingRef.current = next;
      setPendingPage(next);
      interceptorRef.current(pageRef.current, next, commit);
    } else {
      commit();
    }
  }, [moving]);

  const go = useCallback((next: Page, nextIntent?: Intent) => {
    const targetIntent = nextIntent || null;
    if (next === pageRef.current && !pendingRef.current) {
      setIntent(targetIntent);
      return;
    }
    history.pushState({page: next}, '', '#' + next);
    show(next, targetIntent);
  }, [show]);

  useEffect(() => {
    const pop = () => show(fromHash(), null);
    addEventListener('popstate', pop);
    return () => removeEventListener('popstate', pop);
  }, [show]);

  const registerTransition = useCallback((interceptor: TransitionInterceptor | null) => {
    interceptorRef.current = interceptor;
  }, []);

  const done = useCallback(() => setIntent(null), []);
  const value = useMemo(() => ({page, pendingPage, leaving, visits, intent, go, done, registerTransition}), [page, pendingPage, leaving, visits, intent, go, done, registerTransition]);
  return <NavContext.Provider value={value}>{children}</NavContext.Provider>;
}
