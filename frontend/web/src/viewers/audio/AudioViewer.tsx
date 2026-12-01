import type { ViewerProps } from '../core/contract'
import { MediaViewer } from '../media/MediaViewer'

/** Audio viewer (M11): the shared recording viewer over the AAC rendition and its transcript. */
export default function AudioViewer(props: ViewerProps) {
  return <MediaViewer {...props} kind="audio" />
}
