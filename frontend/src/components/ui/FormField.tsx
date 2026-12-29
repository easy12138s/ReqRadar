import type { ReactNode } from 'react';

interface FormFieldProps {
  label: string;
  required?: boolean;
  error?: string;
  help?: ReactNode;
  htmlFor?: string;
  children: ReactNode;
}

export default function FormField({ label, required = false, error, help, htmlFor, children }: FormFieldProps) {
  return (
    <div className="rr-field">
      <label className="rr-field-label" htmlFor={htmlFor}>
        {label}
        {required && <span style={{ color: 'var(--state-error)', marginLeft: 2 }}>*</span>}
      </label>
      {children}
      {error ? (
        <div className="rr-field-error" role="alert">{error}</div>
      ) : (
        help && <div className="rr-field-help">{help}</div>
      )}
    </div>
  );
}
