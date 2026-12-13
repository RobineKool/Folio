import {useEffect, useLayoutEffect, useRef, useState, type CSSProperties} from 'react';
import {switchUi} from '../../uiPreference';
import {clock} from '../format';
import {KEYS, store} from '../store';
import type {Page} from '../types';
import {cancelAction, Dialog} from '../ui/Dialog';
import {useNav} from './nav';

export const MENU: {page: Page; n: string; en: string; zh: string}[] = [
  {page: 'overview', n: '01', en: 'OVERVIEW', zh: '资产总览'},
  {page: 'analysis', n: '02', en: 'ANALYSIS', zh: '盈亏分析'},
  {page: 'collection', n: '03', en: 'COLLECTION', zh: '分类与标签'},
  {page: 'sync', n: '04', en: 'SYNC', zh: '账户与同步'},
  {page: 'adapters', n: '05', en: 'ADAPTERS', zh: '平台与适配包'},
  {page: 'settings', n: '06', en: 'SETTINGS', zh: '备份与设置'},
];
const DAYS = ['SUN', 'MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT'];

function useNow(step = 20000) {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => { const t = window.setInterval(() => setNow(new Date()), step); return () => window.clearInterval(t); }, [step]);
  return now;
}

function DateBlock({quotesAt}: {quotesAt: string | null}) {
  const now = useNow();
  const mm = String(now.getMonth() + 1).padStart(2, '0'), dd = String(now.getDate()).padStart(2, '0');
  return <div className="a-date">
    <span className="ad-num" aria-label={`${now.getMonth() + 1} 月 ${now.getDate()} 日`}>{mm}<i>/</i>{dd}</span>
    <span className="ad-day"><b>{DAYS[now.getDay()]}</b><small>{now.getFullYear()}</small></span>
    <div className="ad-time"><strong>{clock(now)}</strong><span>本机时间<br/>{quotesAt ? '行情更新于 ' + quotesAt : '行情尚未更新'}</span></div>
  </div>;
}

/** The active band is huge; shrink its label until the band's right tip stays inside the column. */
function useMenuFit(page: Page) {
  const nav = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    const fit = () => {
      const root = nav.current;
      const mi = root?.querySelector<HTMLElement>('.mi.is-active');
      const tip = mi?.querySelector<HTMLElement>('.mi-tip');
      const column = root?.closest('.cmd');
      if (!mi || !tip || !column) return;
      const limit = column.getBoundingClientRect().right - 10;
      let fs = 80;
      mi.style.setProperty('--fs', fs + 'px');
      while (fs > 52 && tip.getBoundingClientRect().right > limit) {
        fs -= 2;
        mi.style.setProperty('--fs', fs + 'px');
      }
    };
    fit();
    // Fonts arrive after the first layout; measure again once they are ready.
    void document.fonts?.ready.then(fit);
    // Entrance transforms temporarily move the menu out of its final column. Fit again
    // when they finish so long page names cannot cover the content after startup.
    const node = nav.current;
    node?.addEventListener('animationend', fit);
    addEventListener('resize', fit);
    return () => { removeEventListener('resize', fit); node?.removeEventListener('animationend', fit); };
  }, [page]);
  return nav;
}

export function Command({quotesAt, syncBadge}: {quotesAt: string | null; syncBadge: number}) {
  const {page, pendingPage, go} = useNav();
  const activePage = pendingPage ?? page;
  const menu = useMenuFit(activePage);
  const [welcome, setWelcome] = useState(() => store.get(KEYS.welcome) !== 'seen' || /[?&]welcome\b/.test(location.search));
  const [leaving, setLeaving] = useState(false);
  const [classic, setClassic] = useState(false);
  const closeWelcome = () => { store.set(KEYS.welcome, 'seen'); setLeaving(true); window.setTimeout(() => { setWelcome(false); setLeaving(false); }, 260); };
  // The settings page holds the interface switch itself, so the notice has done its job there.
  useEffect(() => { if (page === 'settings' && welcome) { store.set(KEYS.welcome, 'seen'); setWelcome(false); } }, [page, welcome]);
  const showWelcome = welcome && page !== 'settings';
  return <aside className={'cmd' + (showWelcome ? ' has-welcome' : '')}>
    <DateBlock quotesAt={quotesAt}/>
    {showWelcome && <aside className={'welcome' + (leaving ? ' is-out' : '')} aria-label="新界面说明">
      <span className="wc-tag">NEW</span>
      <div className="wc-body"><strong>持仓簿换上了新界面</strong><p>觉得太花？随时可以切回经典界面，持仓和设置都不受影响。以后也能在 备份与设置 › 界面 里切换。</p>
        <div className="wc-actions"><button className="btn btn-primary btn-sm" onClick={closeWelcome}>先用新界面</button><button className="btn btn-ghost btn-sm" onClick={() => { closeWelcome(); setClassic(true); }}>切回经典界面</button></div></div>
    </aside>}
    <nav className="menu" aria-label="主导航" ref={menu}>
      {MENU.map((m, i) => <button key={m.page} className={'mi' + (activePage === m.page ? ' is-active' : '')} style={{'--i': i} as CSSProperties} aria-current={activePage === m.page ? 'page' : undefined} onClick={() => go(m.page)}>
        <i className="cur"/><span className="mi-n">{m.n}</span><span className="mi-en">{m.en}</span><span className="mi-zh">{m.zh}</span>
        {m.page === 'sync' && syncBadge > 0 && <span className="mi-badge" aria-label={`${syncBadge} 项同步需要处理`}>{syncBadge}</span>}
        <i className="mi-tip" aria-hidden="true"/>
      </button>)}
    </nav>
    <div className="a-brand"><span className="brand-mono">F<b>/</b></span><span className="brand-name">持仓簿<small>FOLIO <b>RELOAD</b></small></span><span className="a-local"><i/>LOCAL &amp;<br/>PRIVATE</span></div>
    {classic && <ClassicDialog onClose={() => setClassic(false)}/>}
  </aside>;
}

export function ClassicDialog({onClose}: {onClose: () => void}) {
  return <Dialog tag="UI" title="切换到经典界面？" onClose={onClose} actions={[cancelAction(), {label: '切换并刷新', kind: 'primary', icon: 'refresh', onClick: () => { store.set(KEYS.welcome, 'seen'); switchUi('classic'); }}]}>
    <p className="am-lead">页面会刷新并打开经典界面，也就是升级前的样子。</p>
    <ul className="am-list">
      <li>两个界面读取同一份本机数据，持仓、设置和备份都不受影响。</li>
      <li>想回来时，点经典界面右上角的“试用新界面”。</li>
      <li>如果新界面打不开，在地址后加上 <code>?ui=classic</code> 也能直接进入经典界面。</li>
    </ul>
  </Dialog>;
}
