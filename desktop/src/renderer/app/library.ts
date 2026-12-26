import { useQueries } from '@tanstack/react-query'
import type { EventFiles, EventSummary, FaceCluster, Segment } from '../../shared/types'
import { ask, queries, useEvents } from './api'

/** The same address for each of several events. */
function useEach<T>(events: string[], of: string): (T | undefined)[] {
  return useQueries({ queries: events.map((e) => ({ queryKey: ['live', `events/${e}/${of}`], queryFn: () => ask<T>('GET', `events/${e}/${of}`) })) }, queries).map((q) => q.data)
}
export const useSummaries = (events: string[]): EventSummary[] => useEach<EventSummary>(events, 'summary').map((s) => s ?? {})
/** Every described shot of a film's events, named as the film names them: with several events, T001 is AT001 or BT001. */
export const useSegments = (events: string[]): Segment[] => useEach<Segment[]>(events, 'segments').flatMap((s, i) => {
  const at = events.length > 1 ? String.fromCharCode(65 + i % 26).repeat(1 + Math.floor(i / 26)) : ''
  return at ? (s ?? []).map((x) => ({ ...x, id: at + x.id, take: at + x.take })) : s ?? []
})
export const useFiles = (events: string[]): (EventFiles | undefined)[] => useEach<EventFiles>(events, 'files')
export const useClusters = (events: string[]): { event: string; cluster: FaceCluster }[] => useEach<FaceCluster[]>(events, 'people').flatMap((list, i) => (list ?? []).map((cluster) => ({ event: events[i]!, cluster })))

/** Face groups still to name, by event. */
export function useNewPeople(): { event: string; count: number }[] {
  const ids = useEvents().map((e) => e.id)
  return useSummaries(ids).flatMap((s, i) => s.new_people ? [{ event: ids[i]!, count: s.new_people }] : [])
}
