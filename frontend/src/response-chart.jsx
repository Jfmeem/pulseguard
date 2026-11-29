import { useId } from 'react'
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { formatDate, formatNumber, formatTime } from './components.jsx'

function ChartTooltip({ active, payload }) {
  const point = payload?.[0]?.payload
  if (!active || !point) return null
  return <div className="chart-tooltip"><strong>{formatDate(point.checked_at)}</strong>
    <span>{formatNumber(point.response_time_ms)} ms · {point.status_code ? `HTTP ${point.status_code}` : 'Health check'}</span>
  </div>
}

export default function ResponseChart({ points, measuredCount }) {
  const id = `latency-${useId().replace(/[^a-zA-Z0-9]/g, '')}`
  return <div className="chart" role="img" aria-label={`Response time for ${measuredCount} checks with latency measurements`}>
    <ResponsiveContainer width="100%" height="100%" minWidth={0}>
      <AreaChart data={points} margin={{ top: 6, left: 0, right: 12, bottom: 2 }}>
        <defs><linearGradient id={id} x1="0" x2="0" y1="0" y2="1">
          <stop offset="0%" stopColor="#199984" stopOpacity={0.25} />
          <stop offset="100%" stopColor="#199984" stopOpacity={0.025} />
        </linearGradient></defs>
        <CartesianGrid vertical={false} stroke="#e5ebf1" strokeDasharray="4 4" />
        <XAxis dataKey="checked_at" tickFormatter={formatTime} minTickGap={33} tickLine={false} axisLine={false} />
        <YAxis tickFormatter={(value) => `${formatNumber(value)} ms`} tickLine={false} axisLine={false} width={63} />
        <Tooltip content={<ChartTooltip />} />
        <Area type="linear" dataKey="response_time_ms" stroke="#138573" fill={`url(#${id})`} strokeWidth={2.4}
          dot={measuredCount <= 4 ? { r: 3, fill: '#138573' } : false} isAnimationActive={false} />
      </AreaChart>
    </ResponsiveContainer>
  </div>
}
