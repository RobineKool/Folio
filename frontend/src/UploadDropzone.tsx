import {FileDropZone} from './FileDropZone';

type Props = {
  kind: 'pdf' | 'csv'; file: File | null; title: string; hint: string;
  disabled?: boolean; onSelect: (file: File | null) => void; onError: (message: string) => void;
};

/** Existing import callers share the same drop target, feedback and validation. */
export function UploadDropzone({kind, file, title, hint, disabled = false, onSelect, onError}: Props) {
  return <FileDropZone label={title} accept={'.' + kind} file={file} disabled={disabled}
    maxBytes={(kind === 'csv' ? 2 : 12) * 1024 * 1024} description={hint} nextAction="预览导入结果"
    onChange={selected => { onError(''); onSelect(selected); }}/>
}
