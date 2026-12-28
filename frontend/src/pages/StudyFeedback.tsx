import { useEffect, useState } from 'react'
import { LoaderCircle } from 'lucide-react'

export function StudyFeedback({ steps }: { steps: string[] }) {
  const [phase, setPhase] = useState(0)
  useEffect(() => {
    const timer = window.setInterval(() => setPhase(value => Math.min(value + 1, steps.length - 1)), 2400)
    return () => window.clearInterval(timer)
  }, [steps.length])
  return <div className="study-working" role="status">
    <LoaderCircle className="study-spin" size={19} />
    <div><strong>{steps[phase]}</strong><div className="study-skeleton" /></div>
  </div>
}

export function errorText(error: unknown) {
  return error instanceof Error ? error.message : '请求未完成，请重试。'
}
