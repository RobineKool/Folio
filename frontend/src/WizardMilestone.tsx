import {useRef} from 'react';
import {Check,Link2,ListChecks,RotateCcw,UserPlus} from 'lucide-react';
import './wizard-milestone.css';

export type SetupMilestone={kind:'account'|'connection'|'task';title:string;name:string;detail:string;fresh?:boolean};
export function WizardMilestone({value}:{value:SetupMilestone}){
 const Icon=value.kind==='account'?UserPlus:value.kind==='connection'?Link2:ListChecks;
 return <section className={'wizard-milestone wizard-setup-notice'+(value.fresh?' is-fresh':'')} role="status" aria-live="polite" aria-atomic="true">
  <span className="wizard-milestone-icon" aria-hidden="true"><Icon size={26}/><i><Check size={12}/></i></span>
  <div className="wizard-milestone-content"><strong>{value.title}</strong><b>{value.name}</b><p>{value.detail}</p></div>
 </section>;
}

export function TaskPlanResult({heading, value}: {heading: string; value: SetupMilestone}) {
 const track = useRef<HTMLDivElement>(null);
 function replay() {
  const el = track.current;
  if (!el) return;
  el.classList.add('play-task-motion');
  for (const animation of el.getAnimations({subtree: true})) {
   animation.currentTime = 0;
   animation.play();
  }
 }
 return <>
  <div className="wizard-plan-heading">
   <h3 tabIndex={-1}>{heading}</h3>
   <button className="text-button wizard-task-replay" type="button" onClick={replay}>
    <RotateCcw size={14} aria-hidden="true"/>重播动效
   </button>
  </div>
  <div ref={track} className={'wizard-task-track' + (value.fresh ? ' play-task-motion' : '')}>
   <WizardMilestone value={value}/>
  </div>
 </>;
}
