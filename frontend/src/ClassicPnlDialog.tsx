import type {ComponentProps} from 'react';
import type {Dialog} from './abyss/ui/Dialog';
import {Modal} from './Modal';

export function ClassicPnlDialog({title, children, onClose, actions, busy, error}: ComponentProps<typeof Dialog>) {
  return <Modal title={title} onClose={onClose} busy={busy} className="rp-classic">
    <div className="modal-body">{children}{error && <p role="alert" className="error">{error}</p>}</div>
    <div className="modal-actions">
      {actions?.map(action => action.disabled && action.note && <small key={action.label}>{action.note}</small>)}
      {actions?.map((action, index) => <button key={index} disabled={busy || action.disabled}
        className={action.kind === 'primary' ? 'primary' : action.kind === 'danger' ? 'danger' : 'secondary'}
        onClick={() => action.onClick(onClose)}>{action.label}</button>)}
    </div>
  </Modal>;
}
