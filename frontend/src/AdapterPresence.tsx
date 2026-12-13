import {useEffect,useLayoutEffect,useRef,useState} from 'react';
import type {ReactNode} from 'react';

type Item={id:string;[key:string]:any};
type Row={item:Item;exiting:boolean};
type Position={left:number;top:number};

export function AdapterPresence({items,children,trailing}:{items:Item[];children:(item:Item)=>ReactNode;trailing:ReactNode}){
 const [rows,setRows]=useState<Row[]>(()=>items.map(item=>({item,exiting:false})));
 const grid=useRef<HTMLDivElement>(null),positions=useRef(new Map<string,Position>()),animations=useRef(new Map<string,Animation>());
 const reduced=()=>window.matchMedia('(prefers-reduced-motion: reduce)').matches||!!grid.current?.closest('.motion-paused');
 useEffect(()=>{
  const ids=new Set(items.map(item=>item.id));
  setRows(previous=>{
   const next=items.map(item=>({item,exiting:false}));
   // Keep departing cards in their original slots until their exit completes.
   // Appending them to the end would visibly reorder the grid before fading.
   previous.forEach((row,index)=>{if(!ids.has(row.item.id))next.splice(index,0,{...row,exiting:true})});
   return next;
  });
  const timer=window.setTimeout(()=>setRows(previous=>previous.filter(row=>!row.exiting)),reduced()?0:240);
  return()=>window.clearTimeout(timer);
 },[items]);
 function layout(){
  if(!grid.current)return;
  const next=new Map<string,Position>(),skip=reduced();
  for(const node of Array.from(grid.current.children) as HTMLElement[]){
   const key=node.dataset.layoutKey!;
   // Offset coordinates ignore scrolling and our in-flight transform animation.
   const current={left:node.offsetLeft,top:node.offsetTop},previous=positions.current.get(key);
   next.set(key,current);
   const running=animations.current.get(key);
   if(skip){running?.cancel();animations.current.delete(key);continue}
   if(!previous||previous.left===current.left&&previous.top===current.top)continue;
   const transform=running?new DOMMatrixReadOnly(getComputedStyle(node).transform):null;
   const x=previous.left-current.left+(transform?.m41||0),y=previous.top-current.top+(transform?.m42||0);
   running?.cancel();
   const animation=node.animate([{transform:`translate(${x}px,${y}px)`},{transform:'translate(0,0)'}],{duration:360,easing:'cubic-bezier(.22,.75,.25,1)'});
   animations.current.set(key,animation);
   animation.onfinish=()=>{if(animations.current.get(key)===animation)animations.current.delete(key)};
  }
  for(const [key,animation] of animations.current)if(!next.has(key)){animation.cancel();animations.current.delete(key)}
  positions.current=next;
 }
 useLayoutEffect(layout,[rows]);
 useEffect(()=>{
  const observer=new ResizeObserver(layout),preference=window.matchMedia('(prefers-reduced-motion: reduce)');
  if(grid.current)observer.observe(grid.current);
  preference.addEventListener('change',layout);
  return()=>{observer.disconnect();preference.removeEventListener('change',layout);for(const animation of animations.current.values())animation.cancel();animations.current.clear()};
 },[]);
 return <div className="platform-grid" ref={grid}>{rows.map(({item,exiting})=><div key={item.id} data-layout-key={'adapter:'+item.id} className="adapter-presence" data-exiting={exiting||undefined} inert={exiting||undefined} aria-hidden={exiting||undefined}><div className="adapter-presence-content">{children(item)}</div></div>)}<div className="platform-add-slot" data-layout-key="import">{trailing}</div></div>
}
