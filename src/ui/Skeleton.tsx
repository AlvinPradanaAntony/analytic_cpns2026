const skeletonShapes = {
  line: 'rounded-lg',
  hero: 'h-hero-height rounded-hero tablet:h-64 stacked:h-[clamp(22rem,18rem+12vw,25rem)] stacked:rounded-hero-stacked',
  stat: 'min-h-32.5 rounded-panel stacked:min-h-26',
} as const

export function Skeleton({ shape = 'line', className = '' }: { shape?: keyof typeof skeletonShapes; className?: string }) {
  return <span className={`block bg-shimmer bg-size-(--background-size-skeleton) motion-safe:animate-shimmer ${skeletonShapes[shape]} ${className}`} />
}
