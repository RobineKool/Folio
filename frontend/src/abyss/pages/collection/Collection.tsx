import {useState, type CSSProperties} from 'react';
import type {TagColor, TagGroup} from '../../../CustomTags';
import {api} from '../../api';
import {useDashboard} from '../../data';
import {useNav} from '../../shell/nav';
import {AssetTile} from '../../ui/AssetTile';
import {cancelAction, Dialog} from '../../ui/Dialog';
import {Icon} from '../../ui/Icon';
import {EmptyPanel, Hub, PageFooter, SectionHead} from '../../ui/PageParts';
import {useToast} from '../../ui/Toast';

const COLORS: Record<TagColor, {name: string; value: string}> = {sage: {name: '松绿', value: '#5df0b0'}, blue: {name: '雾蓝', value: '#6aa8ff'}, amber: {name: '麦金', value: '#ffcf66'}, rose: {name: '玫瑰', value: '#ff94b6'}, violet: {name: '藤紫', value: '#bba7ff'}, slate: {name: '岩灰', value: '#b8c8e5'}};
type Edit = {action: 'create_group' | 'update_group' | 'delete_group' | 'create_tag' | 'update_tag' | 'delete_tag'; group?: TagGroup; tag?: {id: string; name: string}; version: string};

export function Collection() {
  const {state, refresh, showTagGroupNames, setShowTagGroupNames} = useDashboard(), {go} = useNav(), toast = useToast();
  const catalog = state.tag_catalog;
  const [active, setActive] = useState(''), [edit, setEdit] = useState<Edit | null>(null);
  const current = catalog.groups.find((g) => g.id === active) || catalog.groups[0];
  const rows = state.holdings.filter((h) => !h.excluded && !h.hidden_by_default && !h.symbol.startsWith('ROUNDING'));
  const untagged = new Set(rows.filter((h) => !h.custom_tags?.length).map((h) => h.instrument_id || h.id)).size;
  const open = (action: Edit['action'], group?: TagGroup, tag?: Edit['tag']) => setEdit({action, group, tag, version: catalog.version});
  return <>
    <Hub stats={[
      {code: '01 / COLLECTION', label: '自定义分类', value: catalog.groups.length, unit: '组', foot: '用自己的方式整理标的'},
      {code: '02 / BOOKMARKS', label: '书签标签', value: catalog.groups.reduce((n, g) => n + g.tags.length, 0), unit: '个', foot: '同一标的可以贴多个标签'},
      {code: '03 / UNTAGGED', label: '还未贴标签', value: untagged, unit: '个标的', foot: '查看当前持仓中的未标记资产', onClick: () => go('overview', {kind: 'tag', id: 'untagged'})},
    ]}/>
    <section className="psec" aria-label="分类管理"><SectionHead tag="COLLECTION" title="分类与标签" tools={<><button className="tgl" role="switch" aria-checked={showTagGroupNames} onClick={() => setShowTagGroupNames(!showTagGroupNames)}><i aria-hidden="true"/>标签显示分类名</button><button className="btn btn-primary btn-sm" onClick={() => open('create_group')}><Icon name="plus"/>新建分类</button></>}/>
      <p className="pnote">分类决定书签颜色；使用数量按标的去重，同一标的跨平台共用标签。</p>
      {current ? <div className="col-body"><nav className="grp-list" aria-label="自定义分类">{catalog.groups.map((g) => <button key={g.id} className={'grp' + (g.id === current.id ? ' is-sel' : '')} style={{'--tc': COLORS[g.color].value} as CSSProperties} aria-pressed={g.id === current.id} onClick={() => setActive(g.id)}><i aria-hidden="true"/><b>{g.name}</b><small>{g.tags.length} 个标签</small></button>)}</nav>
        <article className="pnl grp-pane" key={current.id}>
          <div className="gp-head"><h3>{current.name}</h3><span className="gp-color" style={{'--tc': COLORS[current.color].value} as CSSProperties}><i/>{COLORS[current.color].name}</span><div className="gp-tools"><button className="text-link" aria-label={'编辑分类 ' + current.name} onClick={() => open('update_group', current)}><Icon name="pencil"/></button><button className="text-link danger-link" aria-label={'删除分类 ' + current.name} onClick={() => open('delete_group', current)}><Icon name="trash"/></button></div></div>
          <p className="gp-sub">点击书签查看带有该标签的持仓</p>
          <div className="gp-tags">{current.tags.map((t) => {
            const examples = [...new Map(rows.filter((h) => h.custom_tags?.some((tag) => tag.id === t.id)).map((h) => [h.instrument_id || h.id, h])).values()].slice(0, 3);
            return <div className="gp-tag" key={t.id}><button className={'bm bm-' + current.color} onClick={() => go('overview', {kind: 'tag', id: t.id})}>{showTagGroupNames && <small>{current.name}</small>}{t.name}</button><span className="gp-use"><b>{catalog.usage[t.id] || 0}</b> 个标的<span className="gp-tiles" aria-hidden="true">{examples.map((h) => <AssetTile key={h.id} asset={h} size={16}/>)}</span></span><div className="gp-acts"><button className="text-link" aria-label={'重命名标签 ' + t.name} onClick={() => open('update_tag', current, t)}><Icon name="pencil"/></button><button className="text-link danger-link" aria-label={'删除标签 ' + t.name} onClick={() => open('delete_tag', current, t)}><Icon name="trash"/></button></div></div>;
          })}</div>
          {!current.tags.length && <p className="gp-none-all">这个分类还没有标签。</p>}
          <button className="btn btn-ghost btn-sm gp-add" onClick={() => open('create_tag', current)}><Icon name="plus"/>添加标签</button>
        </article></div> : <EmptyPanel>先新建一个分类，例如“投资用途”，再添加“长期储备”“备用金”等标签。</EmptyPanel>}
    </section>
    <div className="pnl note-pnl"><Icon name="bookmark"/><div><b>让分类服务于你的投资习惯</b><p>分类和标签独立保存，不改变资产类型、风险或盈亏计算，随加密备份一起保留。持仓详情中的“编辑标签”可以为同一标的选取多个书签。</p></div></div><PageFooter/>
    {edit && <TaxonomyDialog edit={edit} groups={catalog.groups} usage={catalog.usage} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); void refresh(); toast({title: '分类与标签已保存', kind: 'ok'}); }}/ >}
  </>;
}

function TaxonomyDialog({edit, groups, usage, onClose, onSaved}: {edit: Edit; groups: TagGroup[]; usage: Record<string, number>; onClose: () => void; onSaved: () => void}) {
  const {showTagGroupNames} = useDashboard();
  const deleting = edit.action.startsWith('delete'), groupAction = edit.action.endsWith('group');
  const [name, setName] = useState(edit.action.startsWith('create') ? '' : edit.tag?.name || edit.group?.name || '');
  const [color, setColor] = useState<TagColor>(edit.group?.color || 'sage'), [busy, setBusy] = useState(false), [error, setError] = useState('');
  const siblings = groupAction ? groups.filter((g) => g.id !== edit.group?.id) : edit.group?.tags.filter((t) => t.id !== edit.tag?.id) || [];
  const duplicate = siblings.some((s) => s.name.toLocaleLowerCase() === name.trim().toLocaleLowerCase());
  const valid = !!name.trim() && !duplicate;
  const title = (deleting ? '删除' : edit.action.startsWith('create') ? '新建' : '编辑') + (groupAction ? '分类' : '标签');
  async function save() {
    if (busy || !deleting && !valid) return;
    setBusy(true); setError('');
    try { await api('/tags', {version: edit.version, action: edit.action, group_id: edit.group?.id, tag_id: edit.tag?.id, name: name.trim(), color}); onSaved(); }
    catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  return <Dialog tag={deleting ? 'DELETE' : 'BOOKMARK'} title={title} busy={busy} error={error} onClose={onClose} actions={[cancelAction(), {label: deleting ? '确认删除' : '保存', kind: deleting ? 'danger' : 'primary', icon: deleting ? 'trash' : 'check', disabled: !deleting && !valid, note: duplicate ? '该名称已存在' : '请输入名称', onClick: () => void save()}]}>
    {deleting ? <><p className="am-sub">删除“{name}”{groupAction ? `及其 ${edit.group?.tags.length || 0} 个标签` : ''}？相关标的上的书签也会移除。</p><div className="am-note"><Icon name="alert"/><span>{!groupAction && `${usage[edit.tag!.id] || 0} 个标的使用这个标签。`}持仓、成本和盈亏保持不变。</span></div></> : <>
      <label className="fld"><span>{groupAction ? '分类名称' : '标签名称'}</span><span className="inp"><input autoFocus maxLength={40} disabled={busy} value={name} onChange={(e) => setName(e.target.value)} placeholder={groupAction ? '例如：投资用途' : '例如：长期储备'} onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); void save(); } }}/></span></label>
      {duplicate && <p className="pnl-warn">该名称已存在，请换一个名称。</p>}
      {groupAction && <fieldset className="tag-colors"><legend>书签颜色</legend>{Object.entries(COLORS).map(([key, c]) => <button key={key} className={'fp-chip' + (color === key ? ' is-on' : '')} aria-pressed={color === key} style={{'--tc': c.value} as CSSProperties} disabled={busy} onClick={() => setColor(key as TagColor)}><i className="sw"/>{c.name}{color === key && ' ✓'}</button>)}</fieldset>}
      <div className="ed-preview"><span className={'bm bm-' + color}>{showTagGroupNames && <small>{groupAction ? name || '分类' : edit.group?.name}</small>}{groupAction ? '书签效果' : name || '标签'}</span><p className="gp-sub">标的上的书签预览</p></div>
    </>}
  </Dialog>;
}
