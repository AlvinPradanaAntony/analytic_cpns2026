const skeletonShapes = {
  line: 'rounded-lg',
  hero: 'h-hero-height rounded-hero tablet:h-hero-height-tablet stacked:h-101.25',
  stat: 'min-h-32.5 rounded-panel',
} as const

export function Skeleton({ shape = 'line', className = '' }: { shape?: keyof typeof skeletonShapes; className?: string }) {
  return <span className={`block bg-shimmer bg-size-(--background-size-skeleton) motion-safe:animate-shimmer ${skeletonShapes[shape]} ${className}`} />
}
