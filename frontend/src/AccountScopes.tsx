import './accountScopes.css';

type Scope = {
  id: string; label: string; selected: boolean; enabled?: boolean; authorized: boolean; ready?: boolean; verified: boolean; executable?: boolean; overlaps: string[];
};

export function AccountScopes({account, manifest, classic = false}: {
  account: any; manifest?: any; classic?: boolean
}) {
  const scopes: Scope[] = account.scope_status ?? [];
  if (!scopes.length) {
    const labels: string[] = account.partition_names?.length ? account.partition_names :
      [...new Set<string>(account.partitions.map((id: string) =>
        account.partition_labels?.[id] || manifest?.scopes?.[id]?.label || id))];
    return classic ? <p className="help">{labels.join(' · ')}</p> :
      <div className="acc-parts">{labels.map((label, i) => <span className="tg tg-blue" key={i}>{label}</span>)}</div>;
  }
  const selected = scopes.filter(s => s.selected);
  return <div className={'account-scopes' + (classic ? ' classic-scopes' : '')} role="group" aria-label={account.name + '的同步范围'}>
    <div className="scope-totals">
      <span>可用范围 {scopes.length}</span><span>已选 {selected.length}</span>
      <span>最近已核验 {selected.filter(s => s.verified).length}</span>
    </div>
    {scopes.map(s => {
      const ready = s.executable !== false && s.ready !== false;
      const ok = s.verified && ready;
      const text = ok ? '已核验'
        : s.verified ? '已核验 · 待恢复就绪'
        : s.authorized ? '已授权 · 待核验'
        : s.selected && s.enabled === false ? '已选 · 适配包未启用'
        : s.selected ? '已选 · 待授权'
        : '未选';
      return <div className="scope-detail" key={s.id}>
        <span>{s.label}</span>
        <strong className={ok ? 'scope-ok' : s.selected ? 'scope-pending' : ''}>
          {text}
        </strong>
      </div>;
    })}
    {scopes.some(s => s.overlaps.length > 0) &&
      <div className="scope-note">部分范围覆盖同一批资产。总览按核验结果更新，重叠部分只计一次。</div>}
  </div>;
}
