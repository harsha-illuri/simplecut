import type { FaceCluster } from '../../shared/types'
import { act, file } from './api'

/** Where a face's picture is kept. */
let library = ''
export const learnLibrary = async (): Promise<void> => { library = (await window.desktop.config()).library }
export const facePicture = (event: string, face: string): string | undefined => library ? file(`${library}/events/${event}/faces/${face}.jpg`) : undefined

const at = (event: string, cluster: string) => `events/${event}/people/${encodeURIComponent(cluster)}`
export const nameFace = (event: string, cluster: string, as: { name: string } | { person: string }) => act('POST', at(event, cluster), as)
export const ignoreFace = (event: string, cluster: string, ignored = true) => act('POST', `${at(event, cluster)}/ignore`, { ignored })
export const unnameFace = (event: string, cluster: string) => act('DELETE', at(event, cluster))
export const needsName = (c: FaceCluster): boolean => !c.person && !c.ignored
