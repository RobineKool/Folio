import {lazy, Suspense, useDeferredValue, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode} from 'react';
import {FolioProvider, useFolio} from './data';
import {clock, stamp} from './format';
import {attention} from './model';
import {MotionProvider, useMotion} from './motion';
import {Overview} from './pages/overview/Overview';
import {Analysis} from './pages/analysis/Analysis';
import {Collection} from './pages/collection/Collection';
import {Sync} from './pages/sync/Sync';
import {Adapters} from './pages/adapters/Adapters';
import {Settings} from './pages/settings/Settings';
import {Boot, Crash} from './shell/Boot';
import {Command} from './shell/Command';
import {useScreenFit} from './shell/fit';
import {NavProvider, useNav} from './shell/nav';
import {Sea} from './shell/Sea';
import {Tools} from './shell/Tools';
import {ToastProvider} from './ui/Toast';
import type {Page} from './types';
import {loadWaveConfig, subscribeWaveConfig} from './wave/waveFlag';

const LazyWaveTransition = lazy(() => import('./wave/WaveTransition'));

export function App() {
  return <Crash><ToastProvider><MotionProvider><FolioProvider><NavProvider><Shell/></NavProvider></FolioProvider></MotionProvider></ToastProvider></Crash>;
}

/** Visited pages stay mounted (hidden), so filters survive a trip to another page; re-entry replays the entrance. */
function Frame({active, visits, quick, label, children}: {active: boolean; visits: number; quick: boolean; label: string; children: ReactNode}) {
  const ref = useRef<HTMLElement>(null);
  const entered = useRef(-1);
  const {moving, light} = useMotion();
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || !active) return;
    el.classList.remove('is-entering');
    if (entered.current === visits) return;
    entered.current = visits;
    if (light || !moving || (quick && document.documentElement.classList.contains('wave-mode-active'))) return;
    void el.offsetWidth;
    el.classList.add('is-entering');
  }, [active, visits, moving, light, quick]);
  return <section ref={ref} className={'page' + (label !== '资产总览' ? ' ipage' : '') + (active ? ' is-current' : '') + (quick ? ' is-quick' : '')} hidden={!active} aria-label={label}>{children}</section>;
}

const LABEL: Record<Page, string> = {overview: '资产总览', analysis: '盈亏分析', collection: '分类与标签', sync: '账户与同步', adapters: '平台与适配包', settings: '备份与设置'};
const SCREENS: Record<Page, ReactNode> = {
  overview: <Overview/>, analysis: <Analysis/>, collection: <Collection/>,
  sync: <Sync/>, adapters: <Adapters/>, settings: <Settings/>,
};

function Shell() {
  const {state, bootError, error, instanceLabel, names} = useFolio();
  const {page, pendingPage, visits} = useNav();
  // Assemble a new destination at low priority while the wave rises. Keep it
  // hidden until commit, and always include the current page even on a fast cut.
  const preparing = useDeferredValue(pendingPage);
  const {moving, light} = useMotion();
  const [intro] = useState(moving && !light);
  const [seen, setSeen] = useState<Page[]>([page]);
  const [waveActive, setWaveActive] = useState<boolean>(() => loadWaveConfig().active);
  const wipe = useRef<HTMLDivElement>(null);
  const stageRef = useRef<HTMLElement>(null);
  const pagesRef = useRef<HTMLDivElement>(null);
  useScreenFit();
  useEffect(() => subscribeWaveConfig((cfg) => setWaveActive(cfg.active)), []);
  if (!seen.includes(page)) setSeen([...seen, page]);
  const mounted = preparing && !seen.includes(preparing) ? [...seen, preparing] : seen;
  useEffect(() => {
    const el = wipe.current;
    if (!el || !visits || document.documentElement.classList.contains('wave-mode-active')) return;
    el.classList.remove('is-run');
    void el.offsetWidth;
    el.classList.add('is-run');
  }, [visits]);
  const items = useMemo(() => (state ? attention(state, names) : []), [state, names]);
  if (!state) return <Boot error={bootError || error}/>;
  const market = state.market?.state || {};
  const quoted = market.last_success || market.finished_at;
  const today = quoted && new Date(quoted).toDateString() === new Date().toDateString();
  const quotesAt = quoted ? (today ? clock(new Date(quoted)) : stamp(quoted)) : null;
  return <div className={'abyss' + (intro ? ' is-intro' : '') + (light ? ' motion-light' : '')}>
    <a className="skip-link" href="#main" onClick={(e) => { e.preventDefault(); document.getElementById('main')?.focus(); }}>跳转到主要内容</a>
    {instanceLabel && <div className="instance-label" role="status">{instanceLabel}</div>}
    <Sea/>
    <Command quotesAt={quotesAt} syncBadge={items.filter((a) => a.kind === 'error').length}/>
    <Tools/>
    <main className="stage" id="main" tabIndex={-1} ref={stageRef}>
      {error && <div className="offline" role="alert">连接中断：{error}。当前显示上次读取的数据，恢复后会自动更新。</div>}
      <div className="pages" ref={pagesRef}>{mounted.map((p) => <Frame key={p} active={p === page} visits={visits} quick={visits > 0} label={LABEL[p]}>{SCREENS[p]}</Frame>)}</div>
    </main>
    <div className="curtain" aria-hidden="true"/>
    <div className="wipe" ref={wipe} aria-hidden="true"><i/><i/><i/></div>
    {waveActive && moving && <Suspense fallback={null}><LazyWaveTransition stageRef={stageRef} pagesRef={pagesRef}/></Suspense>}
  </div>;
}
