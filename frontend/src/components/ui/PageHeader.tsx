import type { ReactNode } from 'react';
import { ArrowLeft } from 'lucide-react';
import { useNavigate } from 'react-router-dom';

interface PageHeaderProps {
  title: string;
  /** 标题被截断时用于悬停查看完整文本。 */
  titleTooltip?: string;
  /** 保留属性兼容现有调用；页面标题不再展示副标题说明。 */
  subtitle?: string;
  back?: boolean;
  backTo?: string;
  backLabel?: string;
  actions?: ReactNode;
  /** 项目内页面标题使用 h2（项目头部已占用唯一 h1）；全局页默认 h1。 */
  level?: 1 | 2;
}

/** 页面头部：标题仅供无障碍语义，可选返回与 1 主 + 0–2 次操作。 */
export default function PageHeader({ title, titleTooltip, back = false, backTo, backLabel = '返回上一页', actions, level = 1 }: PageHeaderProps) {
  const HeadingTag = level === 2 ? 'h2' : 'h1';
  const navigate = useNavigate();
  if (!back && !actions) {
    return <HeadingTag className="sr-only" title={titleTooltip}>{title}</HeadingTag>;
  }
  return (
    <header className="rr-page-header">
      {back && (
        <button
          type="button"
          className="rr-back-btn"
          aria-label={backLabel}
          title={backLabel}
          onClick={() => (backTo ? navigate(backTo) : navigate(-1))}
        >
          <ArrowLeft size={16} />
        </button>
      )}
      <div className="rr-page-header-main">
        <HeadingTag className="sr-only" title={titleTooltip}>{title}</HeadingTag>
      </div>
      {actions && <div className="rr-page-header-actions">{actions}</div>}
    </header>
  );
}
