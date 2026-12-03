/**
 * A figure that opens to its breakdown (proposal 11.2: "every figure expands
 * to its breakdown"). Native <details>, so it works with the keyboard and a
 * screen reader and never blocks the page.
 */
import { ChevronDown } from 'lucide-react'
import { cn } from '@/lib/utils'

export function Figure({ label, value, rows, strong = false, testId }: {
  label: string
  value: string
  rows: Array<[string, string]>
  strong?: boolean
  testId?: string
}) {
  return (
    <details className="group py-1.5" data-testid={testId}>
      <summary className="flex cursor-pointer list-none items-center justify-between gap-2 [&::-webkit-details-marker]:hidden">
        <span className="text-muted-foreground">{label}</span>
        <span className={cn('flex items-center gap-1 tabular-nums', strong && 'text-base font-semibold')}>
          {value}
          <ChevronDown size={14} aria-hidden className="text-muted-foreground transition-transform group-open:rotate-180" />
        </span>
      </summary>
      <table className="mt-1 w-full text-xs text-muted-foreground" data-testid="breakdown">
        <tbody>
          {rows.map(([name, amount]) => (
            <tr key={name}>
              <td className="py-0.5">{name}</td>
              <td className="py-0.5 text-right tabular-nums">{amount}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  )
}
