export const contentWidth = 'relative mx-auto w-catalog-width max-w-content desktop:left-catalog-offset tablet:w-catalog-width-tablet'
export const panelSurface = 'min-w-0 rounded-panel border border-line bg-surface'
export const displayHeading = 'font-display font-bold leading-heading tracking-heading'
export const controlMotion = 'motion-safe:duration-(--duration-control) motion-safe:ease-out'
export const buttonState = 'enabled:cursor-pointer disabled:not-aria-busy:opacity-55'
export const fieldInput = 'min-h-10.5 w-full min-w-0 flex-1 bg-transparent text-note text-ink caret-accent focus-visible:outline-none placeholder:text-muted tablet:text-base'
export const toolbarColumns = 'grid grid-cols-directory-controls gap-3.25 filters-stacked:grid-cols-2 stacked:grid-cols-1'
export const motionDuration = { dropdown: .14, control: .16, entrance: .26, countUp: .65 } as const

const actionTones = {
  primary: 'rounded-control border-transparent bg-primary text-surface not-disabled:hover:bg-accent',
  lime: 'rounded-full border-transparent bg-lime text-dark not-disabled:hover:bg-lime-hover focus-visible:outline-lime',
  quiet: 'rounded-control border-control-border bg-surface text-primary not-disabled:hover:border-accent not-disabled:hover:bg-tint aria-expanded:border-accent aria-expanded:bg-tint',
} as const

export type ActionTone = keyof typeof actionTones

export function actionClasses(tone: ActionTone) {
  return `inline-flex min-h-touch items-center justify-center gap-1.75 border px-3.25 py-2 text-center text-control leading-control font-emphasis no-underline motion-safe:transition ${controlMotion} not-disabled:active:translate-y-px [&>svg]:size-4.25 ${actionTones[tone]}`
}
