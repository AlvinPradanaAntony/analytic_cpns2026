import { useEffect, useRef } from 'react'
import { animate, useInView, useMotionValue, useReducedMotion, useTransform } from 'motion/react'
import * as m from 'motion/react-m'
import { motionDuration } from './styles'

export function CountUp({ value, format }: { value: number; format: (value: number) => string }) {
  const ref = useRef<HTMLSpanElement>(null)
  const reducedMotion = useReducedMotion()
  const inView = useInView(ref, { once: true })
  const canAnimate = !reducedMotion && typeof IntersectionObserver !== 'undefined'
  const current = useMotionValue(canAnimate ? 0 : value)
  const display = useTransform(current, (number) => format(Math.round(number)))
  const formattedValue = format(value)

  useEffect(() => {
    if (!canAnimate) {
      current.jump(value)
      return
    }
    if (!inView || current.get() === value) return

    const controls = animate(current, value, { duration: motionDuration.countUp, ease: 'easeOut' })
    return () => controls.stop()
  }, [canAnimate, current, inView, value])

  if (!canAnimate) return <span>{formattedValue}</span>

  return <span ref={ref}>
    <span className="sr-only">{formattedValue}</span>
    <span className="inline-grid" aria-hidden="true">
      <span className="invisible col-start-1 row-start-1">{formattedValue}</span>
      <m.span className="col-start-1 row-start-1">{display}</m.span>
    </span>
  </span>
}
