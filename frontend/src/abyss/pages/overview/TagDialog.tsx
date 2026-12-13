import {useRef, useState, type CSSProperties} from 'react';
import {api} from '../../api';
import {cancelAction, Dialog} from '../../ui/Dialog';
import {Icon} from '../../ui/Icon';
import type {Row, TagCatalog} from '../../types';

const LIMIT = 32;
const COLOR: Record<string, string> = {sage: '#5df0b0', blue: '#6aa8ff', amber: '#ffcf66', rose: '#ff94b6', violet: '#b9a3ff', slate: '#a9b8d2'};

/** Same endpoint as the classic TagPicker; the catalog version from opening time guards against conflicts. */
export function TagDialog({h, catalog, onClose, onSaved, onManage}: {h: Row; catalog: TagCatalog; onClose: () => void; onSaved: () => void; onManage: () => void}) {
  const [selected, setSelected] = useState<string[]>(() => (h.custom_tags || []).map((t) => t.id));
  const [search, setSearch] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const version = useRef(catalog.version);
  const saved = useRef(false);
  const q = search.trim().toLowerCase();
  const groups = catalog.groups.map((g) => ({...g, tags: g.tags.filter((t) => !q || (g.name + ' ' + t.name).toLowerCase().includes(q))})).filter((g) => g.tags.length);
  const toggle = (id: string) => { setError(''); setSelected((ids) => (ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id])); };
  async function save(close: () => void) {
    setBusy(true);
    setError('');
    try {
      await api('/holdings/' + h.id + '/tags', {version: version.current, tag_ids: selected});
      saved.current = true;
      close();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }
  const hasTags = catalog.groups.some((g) => g.tags.length);
  return <Dialog tag="TAGS" title={'标签 · ' + h.symbol} onClose={() => saved.current ? onSaved() : onClose()} busy={busy} error={error}
    actions={[cancelAction(), {label: '保存标签', kind: 'primary', icon: 'bookmark', disabled: !hasTags, onClick: (close) => void save(close)}]}>
    <p className="am-sub">{h.name} · 同一标的在各平台共用这组标签，更新持仓后继续保留。</p>
    {hasTags && <label className="search tag-search"><Icon name="search"/><input autoFocus placeholder="搜索分类或标签" aria-label="搜索分类或标签" value={search} onChange={(e) => setSearch(e.target.value)}/></label>}
    {groups.length ? <div className="tag-groups">{groups.map((g) => <fieldset key={g.id} className="tag-group" style={{'--tc': COLOR[g.color] || COLOR.blue} as CSSProperties}>
      <legend>{g.name}</legend>
      <div className="fp-chips">{g.tags.map((t) => {
        const on = selected.includes(t.id);
        return <button key={t.id} className="fp-chip" aria-pressed={on} disabled={busy || (!on && selected.length >= LIMIT)} onClick={() => toggle(t.id)}>
          <Icon name="check" size={14} className="tag-tick"/><span className="tag-choice-label">{t.name}</span>
        </button>;
      })}</div>
    </fieldset>)}</div> : <p className="am-empty">{hasTags ? '没有匹配的标签。' : '还没有标签。先在“分类与标签”里建一个分类，例如“投资用途 → 长期储备”。'}</p>}
    <div className="am-row tag-foot"><span className="am-count">已选 {selected.length} / {LIMIT}</span>
      <span className="tag-links"><button className="text-link" disabled={busy || !selected.length} onClick={() => setSelected([])}>清空选择</button><button className="text-link" disabled={busy} onClick={onManage}>管理分类与标签 ›</button></span></div>
  </Dialog>;
}
