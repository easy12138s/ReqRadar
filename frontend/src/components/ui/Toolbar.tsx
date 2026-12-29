import type { ReactNode } from 'react';

interface ToolbarProps {
  left?: ReactNode;
  right?: ReactNode;
  children?: ReactNode;
  between?: boolean;
}

export default function Toolbar({ left, right, children, between = true }: ToolbarProps) {
  return (
    <div className={`rr-toolbar${between ? ' rr-toolbar--between' : ''}`}>
      {left != null && <div className="rr-toolbar">{left}</div>}
      {children}
      {right != null && <div className="rr-toolbar">{right}</div>}
    </div>
  );
}
