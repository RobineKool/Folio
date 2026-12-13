import {useEffect, useRef, useState} from 'react';
import {ArrowDownRight, ArrowUpRight, LockKeyhole, Pause, Play, ShieldCheck} from 'lucide-react';
import {version} from '../package.json';
import oceanPoster from './assets/folio/ocean.svg';
import prism from './assets/folio/prism.svg';

const pages = [
  {id:'overview', label:'资产总览', english:'OVERVIEW'},
  {id:'holdings', label:'全部持仓', english:'HOLDINGS'},
  {id:'analysis', label:'盈亏分析', english:'ANALYSIS'},
  {id:'tags', label:'分类与标签', english:'COLLECTION'},
  {id:'adapters', label:'平台与适配包', english:'ADAPTERS'},
  {id:'connections', label:'连接与同步', english:'CONNECTIONS'},
];

export function ReloadSidebar({page, onNavigate}:{page:string;onNavigate:(page:string)=>void}) {
  return <aside className="sidebar">
    <a className="reload-brand" href="#" aria-label="持仓簿首页" onClick={e=>{e.preventDefault();onNavigate('overview')}}>
      <span className="reload-monogram" aria-hidden="true">F<span>／</span></span>
      <span className="reload-brand-name">持仓簿<small>FOLIO <b>RELOAD</b></small></span>
    </a>
    <div className="workspace-label"><span>PERSONAL PORTFOLIO</span><b>你的资产，你的节奏。</b></div>
    <nav aria-label="主导航">{pages.map((item,i)=><button key={item.id} aria-label={item.label} aria-current={page===item.id?'page':undefined} className={page===item.id?'active':''} onClick={()=>onNavigate(item.id)}>
      <span className="nav-number" aria-hidden="true">0{i+1}</span>
      <span className="nav-copy"><small>{item.english}</small><strong>{item.label}</strong></span>
      <ArrowUpRight className="nav-arrow" size={17} aria-hidden="true"/>
    </button>)}</nav>
    <div className="sidebar-motif" aria-hidden="true"><span>RE</span><span>LOAD.</span><i/></div>
    <div className="sidebar-bottom"><div className="local-status"><span/>LOCAL & PRIVATE</div><p>数据与凭证加密保存在<br/>这台 Windows 电脑</p><div className="build-label"><ShieldCheck size={13}/>持仓簿 {version} <span>PERSONAL EDITION</span></div></div>
  </aside>;
}

export function ReloadDate() {
  const [now,setNow]=useState(()=>new Date());
  useEffect(()=>{const timer=window.setInterval(()=>setNow(new Date()),60000);return()=>window.clearInterval(timer)},[]);
  return <div className="reload-date" aria-label={'本机日期 '+now.toLocaleDateString('zh-CN')}>
    <span className="date-number">{String(now.getMonth()+1).padStart(2,'0')}<i>/</i>{String(now.getDate()).padStart(2,'0')}</span>
    <span className="date-day">{['SUN','MON','TUE','WED','THU','FRI','SAT'][now.getDay()]}<small>{now.getFullYear()}</small></span>
  </div>;
}

export function useSceneMotion() {
  const [enabled,setEnabled]=useState(()=>{
    if(window.matchMedia('(prefers-reduced-motion: reduce)').matches)return false;
    try{return localStorage.getItem('folio-scene-motion')!=='off'}catch{return true}
  });
  useEffect(()=>{
    const media=window.matchMedia('(prefers-reduced-motion: reduce)');
    const change=()=>{if(media.matches)setEnabled(false)};
    media.addEventListener('change',change);
    return()=>media.removeEventListener('change',change);
  },[]);
  const toggle=()=>setEnabled(current=>{
    try{localStorage.setItem('folio-scene-motion',current?'off':'on')}catch{/* Preference still works in this session. */}
    return !current;
  });
  return {enabled,toggle};
}

export function SceneMotionButton({enabled,onToggle}:{enabled:boolean;onToggle:()=>void}) {
  return <button className="scene-toggle" aria-label={enabled?'暂停动态视觉':'开启动态视觉'} aria-pressed={enabled} onClick={onToggle} title={enabled?'暂停动态视觉':'开启动态视觉'}>{enabled?<Pause size={13}/>:<Play size={13}/>}<span>动态视觉</span></button>;
}

export function ReloadHero({page,motion,onHoldings}:{page:string;motion:boolean;onHoldings:()=>void}) {
  const scene=useRef<HTMLElement>(null);
  const current=pages.find(item=>item.id===page)||pages[0];
  useEffect(()=>{
    const element=scene.current;
    if(!element)return;
    let visible=false;
    const update=()=>{
      element.classList.toggle('is-scene-running',motion&&visible&&!document.hidden);
    };
    const observer=new IntersectionObserver(entries=>{visible=entries[0].isIntersecting;update()});
    observer.observe(element);
    document.addEventListener('visibilitychange',update);
    update();
    return()=>{observer.disconnect();document.removeEventListener('visibilitychange',update);element.classList.remove('is-scene-running')};
  },[motion,page]);
  if(page!=='overview')return <div className="reload-page-title" key={page}><span className="section-index">0{pages.findIndex(item=>item.id===page)+1} / MY PORTFOLIO</span><span className="page-title-en" aria-hidden="true">{current.english}</span><h1>{current.label}<ArrowDownRight size={29}/></h1><p>{page==='holdings'?'每一份持有，都有迹可循。':page==='analysis'?'记录资产变化，理解每一份盈亏。':page==='tags'?'用自己的方式，定义投资的秩序。':'连接你的账户，让每一次更新有据可查。'}</p></div>;
  return <section className={'reload-hero '+(motion?'is-animated':'')} ref={scene} aria-label="资产总览">
    <div className="hero-scene" aria-hidden="true"><img className="hero-poster" src={oceanPoster} alt=""/><img className="hero-shards" src={prism} alt=""/></div>
    <div className="hero-edition" aria-hidden="true">FOLIO / PERSONAL EDITION<span>RELOAD YOUR PERSPECTIVE.</span></div>
    <div className="hero-copy"><div className="hero-kicker"><span/>YOUR PORTFOLIO, RELOADED</div><h1><span>PORTFOLIO</span><strong>RELOAD<span className="hero-period">.</span></strong><small><span>资产总览</span><i>／</i><span>掌握你的每一份可能</span></small></h1><p>汇集每一份持有，看清资产的全貌。</p><button className="hero-link" onClick={onHoldings}>探索我的持仓 <ArrowDownRight size={18}/></button></div>
    <div className="hero-bottom" aria-hidden="true"><span>01 — OVERVIEW</span><span>MAKE EVERY MOMENT COUNT.</span><ArrowDownRight size={17}/></div>
  </section>;
}

export function ReloadBoot({error}:{error:string}) {
  return <div className="boot reload-boot"><span className="boot-word" aria-hidden="true">RELOAD<span>.</span></span><h1>持仓簿</h1><p><LockKeyhole size={14}/>{error||'正在打开本地资产库…'}</p>{error?<button className="primary" onClick={()=>location.reload()}>重新连接</button>:<span className="boot-progress" aria-hidden="true"/>}</div>;
}
