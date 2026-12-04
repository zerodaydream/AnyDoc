import type { ViewerProps } from '../core/contract'
import { MediaViewer } from '../media/MediaViewer'
import './video.css'

/** Video viewer (M12): the shared recording viewer with the picture, its scenes and the transcript. */
export default function VideoViewer(props: ViewerProps) {
  return <MediaViewer {...props} kind="video" />
}
