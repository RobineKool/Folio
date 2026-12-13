import {useState} from 'react';
import {api} from '../../api';
import type {Job} from '../../types';
import {cancelAction, Dialog} from '../../ui/Dialog';

export function ScheduleFields({value, onChange, minimum = 5}: {value: any; onChange: (value: any) => void; minimum?: number}) {
  const patch = (key: string, v: any) => onChange({...value, [key]: v});
  return <div className="schedule-fields"><div className="am-grid2"><label className="fld"><span>同步方式</span><select value={value.mode} onChange={(e) => patch('mode', e.target.value)}><option value="off">仅手动</option><option value="interval">固定间隔</option><option value="daily">每天固定时间</option></select></label><label className="fld"><span>时区</span><select value={value.timezone} onChange={(e) => patch('timezone', e.target.value)}>{['Asia/Hong_Kong', 'Asia/Shanghai', 'Asia/Singapore', 'America/New_York', 'UTC'].map((z) => <option key={z}>{z}</option>)}</select></label></div>
    {value.mode === 'interval' && <label className="fld"><span>间隔分钟数（最低 {minimum} 分钟）</span><span className="inp"><input type="number" min={minimum} max={10080} value={value.minutes} onChange={(e) => patch('minutes', Number(e.target.value))}/></span></label>}
    {value.mode === 'daily' && <label className="fld"><span>每天执行时间（24 小时制，逗号分隔）</span><span className="inp"><input value={value.timesText ?? value.times.join(', ')} onChange={(e) => patch('timesText', e.target.value)} placeholder="09:00, 21:00"/></span></label>}
    {'catch_up' in value && <label className="am-confirm"><input type="checkbox" checked={value.catch_up} onChange={(e) => patch('catch_up', e.target.checked)}/><i/><span>电脑恢复运行后，对错过的计划补跑一次</span></label>}
  </div>;
}

export function scheduleBody(value: any) {
  const {timesText, ...schedule} = value;
  return {...schedule, times: timesText === undefined ? schedule.times : timesText.split(/[,，、]/).map((s: string) => s.trim()).filter(Boolean)};
}

export function ScheduleDialog({job, onClose, onSaved}: {job: Job; onClose: () => void; onSaved: () => void}) {
  const [schedule, setSchedule] = useState<any>(job.config.schedule), [error, setError] = useState(''), [busy, setBusy] = useState(false);
  async function save() {
    setBusy(true); setError('');
    try { await api('/connections/' + job.id, {...job.config, schedule: scheduleBody(schedule)}); onSaved(); }
    catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  return <Dialog tag="SCHEDULE" title={job.name + ' · 同步计划'} onClose={onClose} busy={busy} error={error} actions={[cancelAction(), {label: '保存设置', kind: 'primary', icon: 'check', onClick: () => void save()}]}><ScheduleFields value={schedule} onChange={setSchedule}/><p className="am-sub">自动计划需要本机后台运行。同一来源不会重叠执行；失败时保留上次成功数据，下一计划时间重试。</p></Dialog>;
}
