import {useEffect,useRef,useState,type ReactNode} from 'react';
import {Bookmark,Check,Plus,Pencil,Trash2,X} from 'lucide-react';
import type {Row} from './main';
import './customTags.css';

export type TagColor='sage'|'blue'|'amber'|'rose'|'violet'|'slate';
export type CustomTag={id:string;name:string;group_id:string;group_name:string;color:TagColor};
export type TagGroup={id:string;name:string;color:TagColor;tags:{id:string;name:string}[]};
export type TagCatalog={version:string;groups:TagGroup[];usage:Record<string,number>};
type Api=(path:string,body?:unknown)=>Promise<any>;
const palette:Record<TagColor,string>={sage:'松绿',blue:'雾蓝',amber:'麦金',rose:'玫瑰',violet:'藤紫',slate:'岩灰'};

export function EditorDialog({title,children,onClose}:{title:string;children:ReactNode;onClose:()=>void}){
 const ref=useRef<HTMLDialogElement>(null);
 useEffect(()=>{ref.current?.showModal();return()=>ref.current?.close()},[]);
 return <dialog ref={ref} className="modal tag-dialog" aria-label={title} onCancel={e=>{e.preventDefault();onClose()}}><div className="modal-head"><div><span className="eyebrow">持仓簿 / 本地管理</span><h2>{title}</h2></div><button className="icon-button" onClick={onClose} aria-label="关闭"><X size={19}/></button></div>{children}</dialog>;
}

export function BookmarkTags({row,onEdit,onFilter,activeTag}:{row:Row;onEdit?:(row:Row)=>void;onFilter?:(id:string)=>void;activeTag?:string}){
 if(row.excluded||row.symbol.startsWith('ROUNDING.'))return null;
 return <div className="bookmark-strip" aria-label={row.symbol+' 自定义标签'}>{(row.custom_tags||[]).map(t=><button key={t.id} className={'bookmark-tag bookmark-'+t.color} title={t.group_name+' / '+t.name+(activeTag===t.id?' · 再次点击取消筛选':' · 点击筛选')} aria-pressed={activeTag===t.id} aria-label={(activeTag===t.id?'取消筛选标签 ':'筛选标签 ')+t.group_name+' / '+t.name} onClick={()=>onFilter?.(t.id)}><span className="bookmark-stitch"/><span className="bookmark-group">{t.group_name}</span><strong>{t.name}</strong>{activeTag===t.id&&<Check className="bookmark-selected" size={11}/>}</button>)}{onEdit&&<button className="bookmark-add" onClick={()=>onEdit(row)} aria-label={'设置标签 '+row.symbol}><Bookmark size={13}/>{row.custom_tags?.length?'编辑标签':'打标签'}<Plus size={11}/></button>}</div>;
}

export function TagPicker({row,catalog,api,onClose,onDone,onManage}:{row:Row;catalog:TagCatalog;api:Api;onClose:()=>void;onDone:()=>void;onManage:()=>void}){
 const [selected,setSelected]=useState(()=>row.custom_tags?.map(t=>t.id)||[]),[search,setSearch]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState('');
 // Keep the version from when the picker opened, so a background refresh cannot hide a conflict.
 const version=useRef(catalog.version);
 const toggle=(id:string)=>{setError('');setSelected(ids=>ids.includes(id)?ids.filter(t=>t!==id):[...ids,id])};
 async function save(){setBusy(true);setError('');try{await api('/holdings/'+row.id+'/tags',{version:version.current,tag_ids:selected});onDone()}catch(e){setError((e as Error).message)}finally{setBusy(false)}}
 const groups=catalog.groups.map(g=>({...g,tags:g.tags.filter(t=>(g.name+' '+t.name).toLowerCase().includes(search.toLowerCase()))})).filter(g=>g.tags.length);
 return <EditorDialog title={'标的标签 · '+row.symbol} onClose={onClose}><div className="modal-body"><p className="muted">{row.name} · 同一标的在各平台共用，更新持仓后继续保留。</p><input className="tag-search" autoFocus aria-label="搜索分类或标签" placeholder="搜索分类或标签" value={search} onChange={e=>setSearch(e.target.value)}/>
  {groups.length?groups.map(g=><fieldset className="tag-choice-group" key={g.id}><legend><span className={'color-dot bookmark-'+g.color}/>{g.name}</legend><div>{g.tags.map(t=><button key={t.id} className={'tag-choice bookmark-'+g.color} aria-pressed={selected.includes(t.id)} onClick={()=>toggle(t.id)} disabled={busy||(!selected.includes(t.id)&&selected.length>=32)}><span className="choice-check">{selected.includes(t.id)?<Check size={13}/>:<Plus size={13}/>}</span>{t.name}</button>)}</div></fieldset>):<div className="tag-empty">{catalog.groups.some(g=>g.tags.length)?'没有匹配的标签。':'先创建分类和标签，例如“投资策略 → 长期持有”。'}</div>}
  <div className="tag-picker-foot"><span>已选 {selected.length} / 32</span><button className="text-button" onClick={()=>setSelected([])} disabled={busy||!selected.length}>清空选择</button><button className="text-button" onClick={onManage}>管理分类与标签</button></div>{error&&<div className="notice danger" role="alert">{error}</div>}</div>
  <div className="modal-actions"><button className="secondary" onClick={onClose}>取消</button><button className="primary" disabled={busy} onClick={save}><Bookmark size={15}/>{busy?'保存中…':'保存标签'}</button></div></EditorDialog>;
}

type Edit={action:'create_group'|'update_group'|'delete_group'|'create_tag'|'update_tag'|'delete_tag';group?:TagGroup;tag?:{id:string;name:string};version:string};
export function TagManager({catalog,api,onChange,notify}:{catalog:TagCatalog;api:Api;onChange:()=>void;notify:(s:string)=>void}){
 const [active,setActive]=useState(''),[edit,setEdit]=useState<Edit|null>(null);
 const current=catalog.groups.find(g=>g.id===active)||catalog.groups[0];
 const open=(action:Edit['action'],group?:TagGroup,tag?:{id:string;name:string})=>setEdit({action,group,tag,version:catalog.version});
 return <section className="panel taxonomy-panel"><div className="section-head"><div><h2>分类与标签 <span className="count">{catalog.groups.length}</span></h2><p>用自己的方式整理标的。分类决定书签颜色，每个标的可以贴多个标签。</p></div><button className="primary" onClick={()=>open('create_group')}><Plus size={16}/>新建分类</button></div>
  {catalog.groups.length?<div className="taxonomy-workspace"><nav className="taxonomy-nav" aria-label="自定义分类">{catalog.groups.map(g=><button key={g.id} className={g.id===current?.id?'active':''} aria-pressed={g.id===current?.id} onClick={()=>setActive(g.id)}><span className={'color-dot bookmark-'+g.color}/><strong>{g.name}</strong><small>{g.tags.length}</small></button>)}</nav>{current&&<div className="taxonomy-content"><div className="taxonomy-heading"><div><h3>{current.name}</h3><p>标签数 {current.tags.length} · 关联数量按标的去重</p></div><button className="icon-button" title="编辑分类名称和颜色" aria-label={'编辑分类 '+current.name} onClick={()=>open('update_group',current)}><Pencil size={15}/></button><button className="icon-button" aria-label={'删除分类 '+current.name} onClick={()=>open('delete_group',current)}><Trash2 size={15}/></button></div><div className="taxonomy-tags">{current.tags.map(t=><div className="taxonomy-tag-item" key={t.id}><span className={'bookmark-preview bookmark-'+current.color}><Bookmark size={16}/><strong>{t.name}</strong></span><small>{catalog.usage[t.id]||0} 个标的</small><button className="icon-button" aria-label={'重命名标签 '+t.name} onClick={()=>open('update_tag',current,t)}><Pencil size={14}/></button><button className="icon-button" aria-label={'删除标签 '+t.name} onClick={()=>open('delete_tag',current,t)}><Trash2 size={14}/></button></div>)}</div>{!current.tags.length&&<div className="tag-empty">这个分类还没有标签。</div>}<button className="secondary" onClick={()=>open('create_tag',current)}><Plus size={15}/>添加标签</button></div>}</div>:<div className="taxonomy-intro"><Bookmark size={40}/><h3>为你的投资贴上书签</h3><p>例如创建“投资策略”，再添加“长期持有”“观察中”；<br/>或创建“目标”，添加“养老”“旅行”。</p><button className="secondary" onClick={()=>open('create_group')}>创建第一个分类</button></div>}
  <div className="panel-foot">分类与标签独立保存，不改变资产类型、风险或盈亏计算，并随加密备份一起保留。</div>{edit&&<TaxonomyEditor edit={edit} api={api} onClose={()=>setEdit(null)} onDone={()=>{setEdit(null);onChange();notify('分类与标签已保存')}}/>}</section>;
}

function TaxonomyEditor({edit,api,onClose,onDone}:{edit:Edit;api:Api;onClose:()=>void;onDone:()=>void}){
 const deleting=edit.action.startsWith('delete'),groupAction=edit.action.endsWith('group');
 const [name,setName]=useState(edit.action.startsWith('create')?'':(edit.tag?.name||edit.group?.name||'')),[color,setColor]=useState<TagColor>(edit.group?.color||'sage'),[busy,setBusy]=useState(false),[error,setError]=useState('');
 const title=(deleting?'删除':edit.action.startsWith('create')?'新建':'编辑')+(groupAction?'分类':'标签');
 async function save(){setBusy(true);try{await api('/tags',{version:edit.version,action:edit.action,group_id:edit.group?.id,tag_id:edit.tag?.id,name:name.trim(),color});onDone()}catch(e){setError((e as Error).message)}finally{setBusy(false)}}
 return <EditorDialog title={title} onClose={onClose}><div className="modal-body">{deleting?<p className="delete-explanation">删除“{name}”{groupAction?'及其全部标签':''}？相关标的上的书签也会移除，持仓和成本不受影响。</p>:<><label className="field">{groupAction?'分类名称':'标签名称'}<input autoFocus maxLength={40} value={name} onChange={e=>setName(e.target.value)} placeholder={groupAction?'例如：投资策略':'例如：长期持有'} onKeyDown={e=>{if(e.key==='Enter'&&name.trim()&&!busy)void save()}}/></label>{groupAction&&<fieldset className="tag-color-picker"><legend>书签颜色</legend>{Object.entries(palette).map(([key,label])=><button key={key} type="button" className={'color-option bookmark-'+key} aria-label={label} aria-pressed={color===key} onClick={()=>setColor(key as TagColor)}><span>{color===key&&<Check size={14}/>}</span>{label}</button>)}</fieldset>}<div className="bookmark-sample"><span className={'bookmark-tag bookmark-'+color}><span className="bookmark-stitch"/><span className="bookmark-group">{groupAction?(name||'分类'):edit.group?.name}</span><strong>{groupAction?'书签效果':name||'标签'}</strong></span><small>标的上的书签预览</small></div></>}{error&&<div className="notice danger" role="alert">{error}</div>}</div><div className="modal-actions"><button className="secondary" onClick={onClose}>取消</button><button className={deleting?'secondary tag-delete-confirm':'primary'} disabled={busy||(!deleting&&!name.trim())} onClick={save}>{busy?'保存中…':deleting?'确认删除':'保存'}</button></div></EditorDialog>;
}
