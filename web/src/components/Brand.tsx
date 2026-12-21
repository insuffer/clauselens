import { Scale } from 'lucide-react'

interface BrandProps {
  compact?: boolean
  className?: string
}

export default function Brand({ compact = false, className = '' }: BrandProps) {
  return (
    <div className={`brand ${compact ? 'brand-compact' : ''} ${className}`.trim()}>
      <span className="brand-mark" aria-hidden="true">
        <Scale size={compact ? 18 : 21} strokeWidth={2.3} />
      </span>
      <span className="brand-text">
        <span className="brand-name">衡契</span>
        {!compact && <span className="brand-sub">HENGQI AI</span>}
      </span>
    </div>
  )
}
