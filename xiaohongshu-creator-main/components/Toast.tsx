import React, { useEffect } from 'react';
import { CheckCircle, AlertCircle, Info } from 'lucide-react';
import { Z_INDEX } from '../design-system';

export type ToastType = 'success' | 'error' | 'info';

export interface ToastState {
  show: boolean;
  message: string;
  type: ToastType;
}

interface ToastProps {
  message: string;
  type?: ToastType;
  onClose: () => void;
  duration?: number;
}

const Toast: React.FC<ToastProps> = ({ message, type = 'success', onClose, duration = 3000 }) => {
  useEffect(() => {
    if (duration > 0) {
      const timer = setTimeout(onClose, duration);
      return () => clearTimeout(timer);
    }
  }, [duration, onClose]);

  const config = {
    success: { bg: 'bg-slate-900', Icon: CheckCircle },
    error: { bg: 'bg-red-500', Icon: AlertCircle },
    info: { bg: 'bg-blue-500', Icon: Info }
  };

  const { bg, Icon } = config[type];

  return (
    <div
      className={`fixed top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 flex flex-col items-center gap-3 px-6 py-4 rounded-2xl shadow-2xl animate-fade-in ${bg} text-white min-w-[200px] max-w-[80vw] sm:max-w-md backdrop-blur-md text-center`}
      style={{ zIndex: Z_INDEX.TOAST }}
    >
      <Icon size={28} className="opacity-90" />
      <span className="text-sm font-bold leading-relaxed">{message}</span>
    </div>
  );
};

export default Toast;
