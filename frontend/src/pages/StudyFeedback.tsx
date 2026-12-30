import { CircleAlert, CircleCheck, LoaderCircle } from 'lucide-react'
import type { ReactNode } from 'react'

export function StudyFeedback({ children, tone = 'busy' }: {
  children: ReactNode
  tone?: 'busy' | 'warning' | 'success'
}) {
  const Icon = tone === 'busy' ? LoaderCircle : tone === 'success' ? CircleCheck : CircleAlert
  return <div className={'study-feedback ' + tone} role={tone === 'warning' ? 'alert' : 'status'}>
    <Icon size={17} aria-hidden="true"/>
    <div>{children}</div>
  </div>
}

export function errorText(error: unknown) {
  return error instanceof Error ? error.message : '请求未完成，请重试。'
}
