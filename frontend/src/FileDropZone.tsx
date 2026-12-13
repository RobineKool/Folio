import {useEffect, useId, useRef, useState} from 'react';
import {AlertCircle, CheckCircle2, FileUp} from 'lucide-react';

export function fileSelectionError(files: File[], accept: string, maxBytes: number) {
  if (files.length !== 1) return '请一次选择一个文件，不支持文件夹或多个文件。';
  const file = files[0], extensions = accept.split(',').map(value => value.trim().toLowerCase());
  if (!extensions.some(ext => file.name.toLowerCase().endsWith(ext))) return '文件类型不符，请使用 ' + extensions.join(' 或 ') + ' 文件。';
  if (!file.size) return '文件为空，请重新选择。';
  if (file.size > maxBytes) return '文件过大，最大支持 ' + sizeLimit(maxBytes) + '。';
  return '';
}

const sizeLimit = (bytes: number) => bytes >= 1048576 ? bytes / 1048576 + ' MB' : bytes / 1024 + ' KB';
const hasFiles = (transfer: DataTransfer | null) => Array.from(transfer?.types || []).includes('Files');
type Props = {
  label: string; accept: string; file: File | null; disabled: boolean;
  onChange: (file: File | null) => void; maxBytes?: number; nextAction?: string;
  description?: string; selectedMessage?: string;
};

export function FileDropZone({label, accept, file, disabled, onChange, maxBytes: limit,
  nextAction = '检查文件', description, selectedMessage}: Props) {
  const [dragging, setDragging] = useState(false), [over, setOver] = useState(false), [error, setError] = useState('');
  const input = useRef<HTMLInputElement>(null), zone = useRef<HTMLDivElement>(null), depth = useRef(0), id = useId();
  const maxBytes = limit ?? (accept.includes('.folio-adapter') ? 16 * 1024 * 1024 : 256 * 1024);
  function resetDrag() { depth.current = 0; setDragging(false); setOver(false); }

  useEffect(() => {
    // Visited pages remain mounted. Only a visible zone in the active modal
    // should handle the drag. Busy zones still prevent browser file navigation.
    const active = () => {
      const node = zone.current, modal = Array.from(document.querySelectorAll('dialog:modal')).at(-1);
      return !!node?.getClientRects().length && (!modal || modal.contains(node));
    };
    const enter = (event: DragEvent) => {
      if (!hasFiles(event.dataTransfer) || disabled || !active()) return;
      depth.current++; setDragging(true);
      const inside = !!zone.current?.contains(event.target as Node);
      setOver(inside); setError('');
    };
    const leave = () => { depth.current = Math.max(0, depth.current - 1); if (!depth.current) resetDrag(); };
    const move = (event: DragEvent) => {
      if (!hasFiles(event.dataTransfer) || !active()) return;
      event.preventDefault();
      if (disabled) { if (event.dataTransfer) event.dataTransfer.dropEffect = 'none'; return; }
      setDragging(true);
      const inside = !!zone.current?.contains(event.target as Node);
      setOver(inside);
      if (event.dataTransfer) event.dataTransfer.dropEffect = inside ? 'copy' : 'none';
    };
    const end = (event: DragEvent) => {
      if (!hasFiles(event.dataTransfer)) return;
      if (active()) {
        event.preventDefault();
        if (!disabled && !(event.target instanceof Element && event.target.closest('.file-drop-zone')))
          setError('请把文件拖到虚线区域内，或点击“选择文件”。');
      }
      resetDrag();
    };
    const escape = (event: KeyboardEvent) => { if (event.key === 'Escape') resetDrag(); };
    document.addEventListener('dragenter', enter); document.addEventListener('dragleave', leave);
    document.addEventListener('dragover', move); document.addEventListener('drop', end);
    document.addEventListener('keydown', escape); window.addEventListener('dragend', resetDrag); window.addEventListener('blur', resetDrag);
    if (disabled) resetDrag();
    return () => {
      document.removeEventListener('dragenter', enter); document.removeEventListener('dragleave', leave);
      document.removeEventListener('dragover', move); document.removeEventListener('drop', end);
      document.removeEventListener('keydown', escape); window.removeEventListener('dragend', resetDrag); window.removeEventListener('blur', resetDrag);
    };
  }, [disabled]);

  function select(files: File[], directory = false) {
    if (disabled) return;
    const issue = directory ? '请选择文件，不支持拖入文件夹。' : fileSelectionError(files, accept, maxBytes);
    setError(issue); onChange(issue ? null : files[0]);
    if (input.current) input.current.value = '';
  }
  const state = error ? 'error' : over ? 'over' : dragging ? 'dragging' : file ? 'selected' : 'idle';
  const feedback = over ? '已进入接收区域，松开即可选择。' : dragging ? '虚线区域已亮起，请将文件移入。'
    : file ? selectedMessage || `文件已接收，点击“${nextAction}”继续。` : '也可点击“选择文件”，选择后按本步骤继续。';
  return <div className="file-drop-field">
    <label id={id + '-label'} htmlFor={id}>{label}</label>
    <div ref={zone} className="file-drop-zone" data-state={state} role="group" aria-label={label + '拖放区域'} aria-describedby={id + '-feedback'} aria-disabled={disabled}
      onDragOver={event => { if (hasFiles(event.dataTransfer)) { event.preventDefault(); event.dataTransfer.dropEffect = disabled ? 'none' : 'copy'; } }}
      onDrop={event => {
        if (!hasFiles(event.dataTransfer)) return;
        event.preventDefault(); resetDrag();
        select(Array.from(event.dataTransfer.files), Array.from(event.dataTransfer.items).some(item => item.webkitGetAsEntry?.()?.isDirectory));
      }}>
      <div className="file-drop-icon" aria-hidden="true">{error ? <AlertCircle size={28}/> : file && !dragging ? <CheckCircle2 size={28}/> : <FileUp size={28}/>}</div>
      <strong>{over ? '松开文件，放到这里' : dragging ? '将文件拖到此虚线区域' : file ? '已选择文件' : '将文件拖到这里'}</strong>
      <span className="file-drop-description">{accept.split(',').join(' / ')} · 单个文件 · 最大 {sizeLimit(maxBytes)}</span>
      {description && <span className="file-drop-description">{description}</span>}
      {file && <span className="file-drop-name">{file.name}</span>}
      <input ref={input} id={id} className="file-drop-input" type="file" tabIndex={-1} accept={accept} disabled={disabled}
        onChange={event => { const files = Array.from(event.target.files || []); if (files.length) select(files); }}/>
      <button type="button" className="secondary" disabled={disabled} onClick={() => input.current?.click()}>{file ? '重新选择' : '选择文件'}</button>
    </div>
    <p id={id + '-feedback'} className={'file-drop-feedback' + (error ? ' danger' : '')} role={error ? 'alert' : 'status'} aria-atomic="true">{error || feedback}</p>
  </div>;
}
