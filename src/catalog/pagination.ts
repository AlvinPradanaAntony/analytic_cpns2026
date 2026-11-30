import { unique } from '../catalog'

export const optionsFor = (values: string[]) => unique(values).map((value) => ({ value, label: value }))
const PAGE_SIZE = 12

export function pageFor<T>(rows: T[], requested: number) {
  const count = Math.max(1, Math.ceil(rows.length / PAGE_SIZE))
  const page = Math.min(count, Math.max(1, Math.floor(requested) || 1))
  const offset = (page - 1) * PAGE_SIZE
  return { count, page, offset, visible: rows.slice(offset, offset + PAGE_SIZE) }
}
