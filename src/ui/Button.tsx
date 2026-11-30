import type { ComponentProps } from 'react'
import { actionClasses, buttonState } from './styles'
import type { ActionTone } from './styles'

export function Button({ tone = 'primary', type = 'button', className = '', ...props }: ComponentProps<'button'> & { tone?: ActionTone }) {
  return <button className={`${actionClasses(tone)} ${buttonState} ${className}`} type={type} {...props} />
}

export function ActionLink({ tone = 'primary', className = '', ...props }: ComponentProps<'a'> & { tone?: ActionTone }) {
  return <a className={`${actionClasses(tone)} ${className}`} {...props} />
}
