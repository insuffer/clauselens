import type { RiskLevel, TrendPoint } from '../types'

const RISK_COLORS: Record<string, string> = {
  high: '#ff6b7a',
  medium: '#f5b24a',
  low: '#42d9a5',
}

interface DonutSegment {
  value: number
  color: string
  label?: string
}

interface DonutChartProps {
  segments: DonutSegment[]
  size?: number
  thickness?: number
  centerValue: string | number
  centerLabel?: string
  trackColor?: string
}

export function DonutChart({
  segments,
  size = 168,
  thickness = 18,
  centerValue,
  centerLabel,
  trackColor = 'rgba(125, 165, 210, 0.10)',
}: DonutChartProps) {
  const total = segments.reduce((sum, s) => sum + s.value, 0)
  const radius = (size - thickness) / 2
  const circumference = 2 * Math.PI * radius
  const gap = Math.max(3, thickness * 0.34)
  let offset = 0

  return (
    <div className="donut" style={{ width: size, height: size }}>
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} role="img" aria-label={`${centerLabel || ''} ${centerValue}`}>
        <circle cx={size / 2} cy={size / 2} r={radius} fill="none" stroke={trackColor} strokeWidth={thickness} />
        {total > 0 &&
          segments.map((segment, index) => {
            const fraction = segment.value / total
            const arc = fraction * circumference
            const dash = Math.max(0.01, arc - gap)
            const circle = (
              <circle
                key={index}
                cx={size / 2}
                cy={size / 2}
                r={radius}
                fill="none"
                stroke={segment.color}
                strokeWidth={thickness}
                strokeDasharray={`${dash} ${circumference - dash}`}
                strokeDashoffset={-offset}
                strokeLinecap="round"
                transform={`rotate(-90 ${size / 2} ${size / 2})`}
              />
            )
            offset += arc
            return circle
          })}
      </svg>
      <div className="donut-center">
        <span className="donut-value">{centerValue}</span>
        {centerLabel && <span className="donut-label">{centerLabel}</span>}
      </div>
    </div>
  )
}

interface ScoreRingProps {
  score: number
  riskLevel: RiskLevel
  size?: number
}

export function ScoreRing({ score, riskLevel, size = 92 }: ScoreRingProps) {
  const stroke = 7.5
  const radius = (size - stroke) / 2
  const circumference = 2 * Math.PI * radius
  const color = RISK_COLORS[riskLevel] || RISK_COLORS.low
  const clamped = Math.max(0, Math.min(100, score))
  return (
    <div className="score-ring" style={{ width: size, height: size }}>
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} role="img" aria-label={`综合风险评分 ${score}`}>
        <circle cx={size / 2} cy={size / 2} r={radius} fill="none" stroke="rgba(130, 165, 205, 0.14)" strokeWidth={stroke} />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          fill="none"
          stroke={color}
          strokeWidth={stroke}
          strokeDasharray={`${(clamped / 100) * circumference} ${circumference}`}
          strokeLinecap="round"
          transform={`rotate(-90 ${size / 2} ${size / 2})`}
        />
      </svg>
      <div className="score-ring-center">
        <span className="score-ring-value" style={{ color: riskLevel === 'high' ? '#ff8792' : '#f2f8ff' }}>
          {score}
        </span>
        <span className="score-ring-label">风险指数</span>
      </div>
    </div>
  )
}

function roundedTopBar(x: number, y: number, width: number, height: number, radius: number): string {
  const r = Math.min(radius, width / 2, height)
  const bottom = y + height
  if (height <= 0.5) return `M${x},${bottom} L${x + width},${bottom} Z`
  return [
    `M${x},${bottom}`,
    `L${x},${y + r}`,
    `Q${x},${y} ${x + r},${y}`,
    `L${x + width - r},${y}`,
    `Q${x + width},${y} ${x + width},${y + r}`,
    `L${x + width},${bottom}`,
    'Z',
  ].join(' ')
}

interface TrendChartProps {
  data: TrendPoint[]
}

export function TrendChart({ data }: TrendChartProps) {
  const width = 690
  const height = 214
  const left = 46
  const right = 16
  const top = 26
  const bottom = 32
  const plotW = width - left - right
  const plotH = height - top - bottom
  const maxData = Math.max(1, ...data.map((point) => Math.max(point.contracts, point.highRisk)))
  const yMax = Math.max(10, Math.ceil((maxData * 1.2) / 5) * 5)
  const ticks = [0, yMax / 4, yMax / 2, (yMax * 3) / 4, yMax]
  const groupWidth = plotW / Math.max(data.length, 1)
  const cyanWidth = 18
  const redWidth = 10
  const barGap = 9
  const pairWidth = cyanWidth + barGap + redWidth

  const yFor = (value: number) => top + plotH - Math.min(value / yMax, 1) * plotH

  return (
    <svg
      className="trend-svg"
      viewBox={`0 0 ${width} ${height}`}
      role="img"
      aria-label="近 6 个月审查趋势柱状图"
      preserveAspectRatio="xMidYMid meet"
    >
      <defs>
        <linearGradient id="trendCyan" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="#6fe9ff" />
          <stop offset="55%" stopColor="#42bdf6" />
          <stop offset="100%" stopColor="#2f8cf5" />
        </linearGradient>
        <linearGradient id="trendRed" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="#ff8f96" />
          <stop offset="100%" stopColor="#ff5f70" />
        </linearGradient>
      </defs>

      {ticks.map((tick) => {
        const y = yFor(tick)
        return (
          <g key={tick}>
            <line x1={left} x2={width - right} y1={y} y2={y} stroke="rgba(125, 165, 210, 0.12)" strokeWidth={1} />
            <text x={left - 14} y={y + 4} textAnchor="end" fill="#6f89a8" fontSize={11.5}>
              {Number.isInteger(tick) ? tick : tick.toFixed(1)}
            </text>
          </g>
        )
      })}

      {data.map((point, index) => {
        const center = left + groupWidth * (index + 0.5)
        const startX = center - pairWidth / 2
        const cyanTop = yFor(point.contracts)
        const redTop = yFor(point.highRisk)
        const cyanHeight = top + plotH - cyanTop
        const redHeight = top + plotH - redTop
        return (
          <g key={point.month}>
            <path d={roundedTopBar(startX, cyanTop, cyanWidth, cyanHeight, 9)} fill="url(#trendCyan)" />
            <text x={startX + cyanWidth / 2} y={cyanTop - 9} textAnchor="middle" fill="#eaf4ff" fontSize={12.5} fontWeight={650}>
              {point.contracts}
            </text>
            <path d={roundedTopBar(startX + cyanWidth + barGap, redTop, redWidth, redHeight, 5)} fill="url(#trendRed)" />
            <text x={center} y={height - 8} textAnchor="middle" fill="#8fa8c4" fontSize={12.5}>
              {point.month}
            </text>
          </g>
        )
      })}
    </svg>
  )
}

export function riskColor(level: RiskLevel): string {
  return RISK_COLORS[level] || RISK_COLORS.low
}
