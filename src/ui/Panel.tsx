import type { ComponentPropsWithoutRef } from 'react'
import { panelSurface } from './styles'

export function Panel({ as: Element = 'div', className, ...props }: ComponentPropsWithoutRef<'div'> & { as?: 'div' | 'section' }) {
  return <Element className={className ? `${panelSurface} ${className}` : panelSurface} {...props} />
}
