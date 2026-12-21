import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from 'react'
import ReviewModal, { type ReviewModalTab } from '../components/ReviewModal'

export interface ReviewPrefill {
  text?: string
  title?: string
  counterparty?: string
  filename?: string
}

interface ReviewModalContextValue {
  openReviewModal: (tab?: ReviewModalTab, prefill?: ReviewPrefill) => void
  closeReviewModal: () => void
}

const ReviewModalContext = createContext<ReviewModalContextValue | null>(null)

export function ReviewModalProvider({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false)
  const [tab, setTab] = useState<ReviewModalTab>('file')
  const [prefill, setPrefill] = useState<ReviewPrefill>({})
  const [modalKey, setModalKey] = useState(0)

  const openReviewModal = useCallback((nextTab: ReviewModalTab = 'file', nextPrefill: ReviewPrefill = {}) => {
    setTab(nextTab)
    setPrefill(nextPrefill)
    setModalKey((k) => k + 1)
    setOpen(true)
  }, [])

  const closeReviewModal = useCallback(() => setOpen(false), [])

  const value = useMemo(() => ({ openReviewModal, closeReviewModal }), [openReviewModal, closeReviewModal])

  return (
    <ReviewModalContext.Provider value={value}>
      {children}
      {open && <ReviewModal key={modalKey} initialTab={tab} prefill={prefill} onClose={closeReviewModal} />}
    </ReviewModalContext.Provider>
  )
}

export function useReviewModal(): ReviewModalContextValue {
  const ctx = useContext(ReviewModalContext)
  if (!ctx) throw new Error('useReviewModal must be used inside ReviewModalProvider')
  return ctx
}
