import {groupModes,type CustomGroup} from './portfolioGrouping';

/** Shared by allocation and holdings, so both menus offer the same dimensions. */
export function GroupOptions({groups=[]}:{groups?:CustomGroup[]}){
 return <>{Object.entries(groupModes).map(([key,label])=><option key={key} value={key}>{label}</option>)}{groups.length>0&&<optgroup label="自定义分类">{groups.map(g=><option key={g.id} value={'custom:'+g.id}>{'按'+g.name}</option>)}</optgroup>}</>;
}
