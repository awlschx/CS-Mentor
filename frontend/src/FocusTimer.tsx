import { useEffect, useState } from 'react'
import { Pause, Play, RotateCcw, Timer } from 'lucide-react'
import { create } from 'zustand'
import { persist } from 'zustand/middleware'

const duration = 25 * 60
interface Clock { deadline: number | null; remaining: number }

// Store a deadline so a background tab or refresh never stretches a session.
const useClock = create<Clock>()(persist<Clock>(() => ({ deadline: null, remaining: duration }), {
  name: 'csm.focus',
}))
function secondsLeft(clock: Clock) {
  return clock.deadline ? Math.max(0, Math.ceil((clock.deadline - Date.now()) / 1000)) : clock.remaining
}

export default function FocusTimer() {
  const clock = useClock()
  const [tick, setTick] = useState(() => secondsLeft(clock))
  useEffect(() => {
    if (!clock.deadline) return
    const update = () => {
      const seconds = secondsLeft(clock)
      setTick(seconds)
      if (!seconds) useClock.setState({ deadline: null, remaining: 0 })
    }
    update()
    const handle = window.setInterval(update, 500)
    return () => window.clearInterval(handle)
  }, [clock])
  const seconds = clock.deadline ? tick : clock.remaining
  const text = String(Math.floor(seconds / 60)).padStart(2, '0') + ':' + String(seconds % 60).padStart(2, '0')
  const label = clock.deadline ? '暂停计时' : seconds && seconds < duration ? '继续计时' : '开始专注'
  function toggle() {
    const remaining = secondsLeft(clock) || duration
    useClock.setState({ remaining, deadline: clock.deadline ? null : Date.now() + remaining * 1000 })
  }
  return <section className="focus-box" aria-label="专注计时">
    <div className="focus-name" role="status"><Timer size={16}/>{seconds ? '专注计时' : '专注完成'}
      {(clock.deadline || seconds !== duration) && <button aria-label="重置计时" title="重置计时" onClick={() => useClock.setState({ deadline: null, remaining: duration })}><RotateCcw size={14}/></button>}
    </div>
    <div className="focus-line">
      <time>{text}</time>
      <button aria-label={label} title={label + ' · ' + text} onClick={toggle}>
        {clock.deadline ? <Pause size={15} fill="currentColor"/> : <Play size={15} fill="currentColor"/>}
      </button>
    </div>
  </section>
}
