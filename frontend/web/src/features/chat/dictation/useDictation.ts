import { useCallback, useEffect, useRef, useState } from 'react'
import { currentToken } from '../../../lib/auth'

/**
 * Live dictation: microphone -> 16 kHz PCM worklet -> WebSocket /api/dictation, which answers with the text so far
 * as it changes and the final text after stop. `analyser` feeds the waveform. Protocol: backend/api/dictation.py.
 */
export type DictationPhase = 'idle' | 'starting' | 'live' | 'finishing'

type Rig = {
  ws: WebSocket
  ctx: AudioContext
  stream: MediaStream
  worklet: AudioWorkletNode
  analyser: AnalyserNode
  finish?: (text: string | null) => void
}

const FINAL_TIMEOUT_MS = 15_000

export const dictationSupported = () =>
  typeof window !== 'undefined' && !!navigator.mediaDevices?.getUserMedia && 'AudioWorkletNode' in window

function micError(e: unknown): string {
  const name = e instanceof DOMException ? e.name : ''
  if (name === 'NotAllowedError' || name === 'SecurityError') return 'Microphone access is blocked. Allow it in your browser to dictate.'
  if (name === 'NotFoundError') return 'No microphone found.'
  return 'The microphone could not be started.'
}

export function useDictation() {
  const [phase, setPhase] = useState<DictationPhase>('idle')
  const [text, setText] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [analyser, setAnalyser] = useState<AnalyserNode | null>(null)
  const [startedAt, setStartedAt] = useState(0)
  const rig = useRef<Rig | null>(null)

  const teardown = useCallback(() => {
    const r = rig.current
    rig.current = null
    if (!r) return
    r.finish?.(null)
    r.stream.getTracks().forEach((t) => t.stop())
    r.worklet.port.onmessage = null
    void r.ctx.close()
    r.ws.onmessage = r.ws.onclose = r.ws.onerror = null
    if (r.ws.readyState <= WebSocket.OPEN) r.ws.close()
    setAnalyser(null)
  }, [])

  const fail = useCallback(
    (message: string) => {
      teardown()
      setError(message)
      setText('')
      setPhase('idle')
    },
    [teardown],
  )

  const start = useCallback(async () => {
    if (rig.current) return
    setError(null)
    setText('')
    setPhase('starting')
    let stream: MediaStream
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } })
    } catch (e) {
      fail(micError(e))
      return
    }
    const ctx = new AudioContext()
    try {
      await ctx.audioWorklet.addModule(new URL('./pcm-worklet.js', import.meta.url))
    } catch {
      stream.getTracks().forEach((t) => t.stop())
      void ctx.close()
      fail('Dictation could not start in this browser.')
      return
    }
    const source = ctx.createMediaStreamSource(stream)
    const worklet = new AudioWorkletNode(ctx, 'pcm-16k')
    const an = ctx.createAnalyser()
    an.fftSize = 1024
    source.connect(worklet)
    source.connect(an)
    const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/api/dictation`)
    ws.binaryType = 'arraybuffer'
    const r: Rig = { ws, ctx, stream, worklet, analyser: an }
    rig.current = r

    const early: ArrayBuffer[] = [] // audio from before the socket opened: the first word is never lost
    worklet.port.onmessage = (e: MessageEvent<{ pcm: ArrayBuffer; final: boolean }>) => {
      if (ws.readyState === WebSocket.OPEN) ws.send(e.data.pcm)
      else early.push(e.data.pcm)
      if (e.data.final && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'stop' }))
    }
    ws.onopen = () => {
      ws.send(JSON.stringify({ token: currentToken() }))
      early.splice(0).forEach((b) => ws.send(b))
    }
    ws.onmessage = (e: MessageEvent<string>) => {
      const msg = JSON.parse(e.data) as { type: string; text?: string; message?: string }
      if (msg.type === 'text') setText(msg.text ?? '')
      else if (msg.type === 'final') {
        const done = r.finish
        r.finish = undefined
        done?.(msg.text ?? '')
      } else if (msg.type === 'error') fail(msg.message ?? 'Dictation failed. Try again.')
    }
    ws.onerror = ws.onclose = () => {
      if (rig.current === r) fail('Dictation was cut off. Try again.')
    }
    setAnalyser(an)
    setStartedAt(performance.now())
    setPhase('live')
  }, [fail])

  /** Stop listening and wait for the final text (null if it failed). */
  const stop = useCallback(async (): Promise<string | null> => {
    const r = rig.current
    if (!r || r.finish) return null // not dictating, or already finishing
    setPhase('finishing')
    r.stream.getTracks().forEach((t) => t.stop()) // the mic light goes off at once
    const final = await new Promise<string | null>((resolve) => {
      const timer = setTimeout(() => resolve(null), FINAL_TIMEOUT_MS)
      r.finish = (t) => {
        clearTimeout(timer)
        resolve(t)
      }
      r.worklet.port.postMessage('flush') // the worklet's answer sends the last audio, then stop
    })
    if (rig.current === r) {
      teardown() // else a failure already tore down and said why
      if (final === null) setError('Dictation did not finish. Try again.')
    }
    setText('')
    setPhase('idle')
    return final
  }, [teardown])

  /** Throw the recording away. */
  const cancel = useCallback(() => {
    teardown()
    setText('')
    setPhase('idle')
  }, [teardown])

  useEffect(() => teardown, [teardown])

  return { phase, text, error, analyser, startedAt, start, stop, cancel, clearError: () => setError(null) }
}
