import type { ReactNode } from 'react';
import { Modal } from 'antd';

interface ConfirmDialogProps {
  open: boolean;
  title: string;
  description?: ReactNode;
  impact?: ReactNode;
  confirmText?: string;
  cancelText?: string;
  danger?: boolean;
  loading?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

/** 统一危险/不可逆操作确认框：标题写明对象，主操作可 loading，危险确认红色。 */
export default function ConfirmDialog({
  open,
  title,
  description,
  impact,
  confirmText = '确认',
  cancelText = '取消',
  danger = false,
  loading = false,
  onConfirm,
  onCancel,
}: ConfirmDialogProps) {
  return (
    <Modal
      open={open}
      title={title}
      onOk={onConfirm}
      onCancel={onCancel}
      okText={confirmText}
      cancelText={cancelText}
      okButtonProps={{ danger, loading, disabled: loading }}
      cancelButtonProps={{ disabled: loading }}
      mask={{ closable: !danger && !loading }}
      closable={!loading}
      destroyOnHidden
    >
      {description && <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)', lineHeight: 1.6 }}>{description}</div>}
      {impact && (
        <div
          className="rr-banner"
          style={{
            marginTop: 12,
            background: danger ? 'var(--state-error-bg)' : 'var(--state-warning-bg)',
            borderColor: danger ? 'var(--state-error-border)' : 'var(--state-warning-border)',
            color: danger ? 'var(--state-error)' : 'var(--state-warning)',
          }}
        >
          {impact}
        </div>
      )}
    </Modal>
  );
}
