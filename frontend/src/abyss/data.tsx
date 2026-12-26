// Local data for the new interface: /bootstrap once, then /dashboard every 5 seconds. A poll that
// returns the same data does not re-render, so charts and lists do not replay their animations.
import {createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode} from 'react';
import {setPlatformNames} from '../portfolioGrouping';
import {withAccountTags} from '../accountTags';
import {api, csrfToken, setToken} from './api';
import {SOURCE_NAMES} from './model';
import type {Dashboard} from './types';
import {KEYS, store} from './store';

type Folio = {
  state: Dashboard | null;
  base: string;
  error: string;
  bootError: string;
  instanceLabel: string;
  names: Record<string, string>;
  changingBase: boolean;
  showTagGroupNames: boolean;
  setShowTagGroupNames: (show: boolean) => void;
  refresh: () => Promise<boolean>;
  changeBase: (base: string) => Promise<void>;
};
const FolioContext = createContext<Folio | null>(null);
export function useFolio() {
  const value = useContext(FolioContext);
  if (!value) throw new Error('useFolio outside FolioProvider');
  return value;
}
/** For screens that only render once data is there. */
export function useDashboard() {
  const folio = useFolio();
  return {...folio, state: folio.state!};
}

export function FolioProvider({children}: {children: ReactNode}) {
  const [state, setState] = useState<Dashboard | null>(null);
  const [base, setBase] = useState('USD');
  const [ready, setReady] = useState(false);
  const [error, setError] = useState('');
  const [bootError, setBootError] = useState('');
  const [instanceLabel, setInstanceLabel] = useState('');
  const [changingBase, setChangingBase] = useState(false);
  const [showTagGroupNames, setGroupNames] = useState(() => store.get(KEYS.tagGroupNames) === 'on');
  const setShowTagGroupNames = useCallback((show: boolean) => {
    setGroupNames(show);
    store.set(KEYS.tagGroupNames, show ? 'on' : 'off');
  }, []);
  const last = useRef('');
  const baseRef = useRef(base);
  const request = useRef(0);
  const pendingRequest = useRef(0);
  const savingBase = useRef(false);

  const refresh = useCallback(async () => {
    const serial = ++request.current;
    pendingRequest.current = serial;
    const requestedBase = baseRef.current;
    try {
      const response = await fetch('/api/dashboard?base=' + encodeURIComponent(requestedBase), {headers: {'X-Folio-Token': csrfToken()}});
      const text = await response.text();
      if (serial !== request.current || requestedBase !== baseRef.current) return false;
      if (!response.ok) {
        let detail = '';
        try { detail = JSON.parse(text).detail; } catch { /* not JSON */ }
        throw new Error(typeof detail === 'string' && detail ? detail : '读取本地资产库失败。');
      }
      setError('');
      if (text === last.current) return true;
      const next = JSON.parse(text) as Dashboard;
      if (!Array.isArray(next.holdings) || next.base !== requestedBase) throw new Error('本地资产库返回了无效数据，请重试。');
      last.current = text;
      setPlatformNames(next.platforms || []);
      // Commit the currency and its values together. A failed or slow request must never relabel old amounts.
      setBase(requestedBase);
      setState({...next, holdings: withAccountTags(next.holdings)});
      return true;
    } catch (e) {
      if (serial === request.current) setError((e as Error).message || '连接中断');
      return false;
    } finally {
      if (pendingRequest.current === serial) pendingRequest.current = 0;
    }
  }, []);

  useEffect(() => {
    let alive = true;
    api('/bootstrap').then((r) => {
      if (!alive) return;
      setToken(r.token);
      baseRef.current = r.settings.base;
      setBase(r.settings.base);
      setInstanceLabel(r.instance_label || '');
      if (r.instance_label) document.title = r.instance_label + ' · 持仓簿';
      setReady(true);
    }).catch((e: Error) => { if (alive) setBootError(e.message); });
    return () => { alive = false; ++request.current; };
  }, []);

  useEffect(() => {
    if (!ready) return;
    void refresh();
    // A slow poll must be allowed to finish. Manual refreshes can still supersede it.
    const timer = window.setInterval(() => { if (!savingBase.current && !pendingRequest.current) void refresh(); }, 5000);
    return () => window.clearInterval(timer);
  }, [ready, refresh]);

  const changeBase = useCallback(async (value: string) => {
    if (savingBase.current || value === baseRef.current) return;
    savingBase.current = true;
    setChangingBase(true);
    try {
      await api('/settings/base?base=' + encodeURIComponent(value), {});
      ++request.current;
      baseRef.current = value;
      last.current = '';
      if (!await refresh()) throw new Error('新货币已保存，资产数据尚未刷新。暂时保留原币种金额，连接恢复后自动更新。');
    } finally {
      savingBase.current = false;
      setChangingBase(false);
    }
  }, [refresh]);

  const names = useMemo(() => {
    const out = {...SOURCE_NAMES};
    for (const p of state?.platforms || []) out['custom.' + p.id] = p.name;
    return out;
  }, [state?.platforms]);

  const value = useMemo<Folio>(() => ({state, base, error, bootError, instanceLabel, names, changingBase, refresh, changeBase,
    showTagGroupNames, setShowTagGroupNames}), [state, base, error, bootError, instanceLabel, names, changingBase,
    refresh, changeBase, showTagGroupNames, setShowTagGroupNames]);
  return <FolioContext.Provider value={value}>{children}</FolioContext.Provider>;
}
