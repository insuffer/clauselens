import { useEffect, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { X } from 'lucide-react'

interface ModalProps {
  onClose: () => void
  children: ReactNode
  maxWidth?: number | string
  className?: string
  dismissible?: boolean
  showClose?: boolean
  labelledBy?: string
}

export default function Modal({
  onClose,
  children,
  maxWidth = 620,
  className = '',
  dismissible = true,
  showClose = true,
  labelledBy,
}: ModalProps) {
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && dismissible) onClose()
    }
    document.addEventListener('keydown', onKeyDown)
    const previous = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => {
      document.removeEventListener('keydown', onKeyDown)
      document.body.style.overflow = previous
    }
  }, [onClose, dismissible])

  return createPortal(
    <div
      className="modal-overlay"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && dismissible) onClose()
      }}
    >
      <div
        className={`modal-panel ${className}`.trim()}
        style={{ maxWidth: typeof maxWidth === 'number' ? `${maxWidth}px` : maxWidth }}
        role="dialog"
        aria-modal="true"
        aria-labelledby={labelledBy}
      >
        {showClose && (
          <button type="button" className="modal-close" onClick={onClose} aria-label="关闭弹窗">
            <X size={18} />
          </button>
        )}
        {children}
      </div>
    </div>,
    document.body,
  )
}
