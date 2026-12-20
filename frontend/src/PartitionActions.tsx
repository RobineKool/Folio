import {useState} from 'react';
import type {Row} from './main';
import {Modal} from './Modal';
import './partitions.css';

type Action=(row:Row)=>void;
type Choice={members:Row[]; run:Action};

export function usePartitionActions() {
  const [choice,setChoice]=useState<Choice|null>(null);
  // Aggregate rows are display-only. Every mutation targets a concrete source.
  const choose=(run:Action)=>(row:Row)=>{
    if(row.partition_parts)setChoice({members:row.partition_parts,run});
    else run(row);
  };
  const dialog=choice&&<Modal title={choice.members[0].symbol+' · 选择分区'} onClose={()=>setChoice(null)}>
    <div className="modal-body partition-picker">
      <p className="help">各分区独立记录成本和盈亏，请选择要查看或修改的余额。</p>
      {choice.members.map(h=><button key={h.id} className="secondary" onClick={()=>{setChoice(null);choice.run(h)}}>
        <b>{h.partition_name}</b><span>{h.quantity} {h.symbol}</span>
      </button>)}
    </div>
  </Modal>;
  return {dialog,choose};
}
