import React, { createContext, useContext, useCallback, ReactNode } from 'react';
import { toast } from 'sonner';
import { Toaster } from '@/components/ui/sonner';
import { t } from '../i18n';

export type ToastType = 'success' | 'error' | 'info' | 'warning';

interface ToastContextType {
  addToast: (message: string, type: ToastType, duration?: number) => void;
}

const ToastContext = createContext<ToastContextType | undefined>(undefined);

export const useToast = (): ToastContextType => {
  const context = useContext(ToastContext);
  if (!context) {
    throw new Error('useToast must be used within a ToastProvider');
  }
  return context;
};

/**
 * Turn whatever a caller passed into a sentence.
 *
 * Callers routinely pass `data.detail` straight from an API error. For most
 * errors that is a string, but a FastAPI validation error (422) makes it a list
 * of objects, and rendering an object crashes React and blanks the entire app.
 * The invite form did exactly that for an email the server would not accept.
 * Coercing here closes it for every caller at once instead of one at a time.
 */
function toSentence(message: unknown): string {
  if (typeof message === 'string') return message;
  if (Array.isArray(message)) {
    const parts = message
      .map((m) => (m && typeof m === 'object' && 'msg' in m ? String((m as { msg: unknown }).msg) : ''))
      .filter(Boolean);
    if (parts.length) return parts.join(' ');
  }
  return t('Something went wrong. Please try again.');

}

export const ToastProvider: React.FC<{children: ReactNode}> = ({ children }) => {
  const addToast = useCallback((message: string, type: ToastType, duration: number = 5000) => {
    toast[type](toSentence(message), { duration });
  }, []);

  return (
    <ToastContext.Provider value={{ addToast }}>
      {children}
      <Toaster position="top-right" />
    </ToastContext.Provider>
  );
};
