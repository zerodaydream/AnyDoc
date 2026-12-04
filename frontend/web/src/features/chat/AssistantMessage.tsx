import { CircleAlert, ChevronDown, Lightbulb, Share, Square } from 'lucide-react'
import { useEffect, useState } from 'react'
import { LogoMark, type MarkState } from '../../components/Logo'
import type { AnswerStatus, Citation, Closest, Feedback, RewriteStyle, Segment, WebResult } from '../../lib/api'
import { SourceQuote } from '../citations/Citations'
import { MathText } from './TeX'
import { numbered, type LiveAnswer } from './answerReducer'
import { Followups } from './Followups'
import { revealSegments, useRevealed } from './smoothReveal'
import { AnswerMarkdown } from './AnswerMarkdown'
import { joinSegments } from './markdown'
import { ThinkingBlock } from './ThinkingBlock'
import { WaitingLine } from './WaitingLine'
import { AnswerFeedback } from './AnswerFeedback'
import { answerText } from './answerText'
import { ActionButton, CopyButton } from './MessageActions'
import { RewriteMenu } from './RewriteMenu'
import { WebAnswer } from './WebAnswer'
import { messageTime, stamp } from '../../lib/time'
import { Tooltip } from '../../components/ui/Tooltip'

type Props = {
  id: string
  segments: Segment[]
  status: AnswerStatus | 'streaming' | string
  closest?: Closest[]
  error?: string | null
  route?: LiveAnswer['route']
  blocks?: number
  reasoning?: string | null
  suggestion?: string | null // older answers: a one-line next-step hint
  followups?: string[] | null
  onAsk?: (question: string) => void // given for the latest answer only: its follow-ups can be asked
  web?: WebResult | null
  webSearching?: string | null
  thinkingStartedAt?: number | null
  thinkingMs?: number | null
  live?: boolean // the answer to a question just asked: the mark draws itself in
  sessionId?: string // with a saved answer id: thumbs up/down are offered
  feedback?: Feedback | null
  onFeedback?: (messageId: string, f: Feedback | null) => void
  onRewrite?: (style: RewriteStyle) => void // its question asked again (hidden while another answer streams)
  onShare?: () => void // opens the public-link dialog for this answer
  createdAt?: string // when the answer was saved: shown under the actions, in the reader's timezone
}

const toCitation = (c: Closest): Citation => ({ ...c, match: 'exact', score: 0, flags: [] })

/** What to say when the document has no answer: plainly, and what happens next (web search, nearby passages). */
function abstainText(webSearching: string | null | undefined, web: WebResult | null | undefined): string {
  const missed = 'I couldn’t find an answer to this in your document'
  if (webSearching && !web) return `${missed}, so I’m checking the web as well.`
  if (web) return `${missed}, so I checked the web as well.`
  return `${missed}. Asking it in other words may help.`
}
const SHOWN = 3
const HOLD_MS = 1500 // longest the answer waits for its reasoning to be shown

export function AssistantMessage({ id, segments, status, closest = [], error, reasoning, suggestion, followups, onAsk, web, webSearching, thinkingStartedAt, thinkingMs, live = false, sessionId, feedback, onFeedback, onRewrite, onShare, createdAt }: Props) {
  const [expanded, setExpanded] = useState(false)
  // `streaming`: the server is still sending; `typing`: the text on screen is still catching up (smoothReveal.ts).
  const received = status === 'streaming'
  const total = segments.reduce((n, s) => n + s.text.length, 0)
  // Reasoning first, then the answer: a fast model (Groq) can send both within a few hundred ms, so the answer waits
  // until the reasoning is on screen, but never longer than HOLD_MS after it arrived (long summaries never stall it).
  const reasoningLen = reasoning?.length ?? 0
  const thoughtRevealed = useRevealed(`thinking:${id}`, reasoningLen, live, live && received && thinkingMs == null)
  // Once the stream has ended the reasoning is shown whole: pacing it after the fact would fake a model still thinking.
  const thoughtShown = received ? thoughtRevealed : reasoningLen
  const answered = segments.some((s) => s.text)
  const catchingUp = live && received && reasoningLen > 0 && thoughtShown < reasoningLen
  const [heldLongEnough, setHeldLongEnough] = useState(false)
  useEffect(() => {
    if (!answered || !catchingUp || heldLongEnough) return
    const t = setTimeout(() => setHeldLongEnough(true), HOLD_MS)
    return () => clearTimeout(t)
  }, [answered, catchingUp, heldLongEnough])
  const holding = catchingUp && !heldLongEnough
  const revealed = useRevealed(id, holding ? 0 : total, live, live && received) // a live answer reveals from its start, even if it arrived whole
  const streaming = received || revealed < total
  const animating = live || revealed < total // saved answers render still
  const segs = numbered(revealSegments(segments, revealed)).map((s) => (s.complete ? s : { ...s, numbered: [] }))
  // Source offset already on screen when mounted: no fade-in replay.
  const [firstShown] = useState(() => joinSegments(segs.map((s) => s.text)).source.length)
  const sources = segs.flatMap((s) => (s.retracted ? [] : s.numbered))
  const hasText = segs.some((s) => s.text && !s.retracted)
  const webStarted = !!(webSearching || web)
  // The server only searches the web after the document answer is final, so an empty answer then is an abstention.
  const abstained = status === 'insufficient_evidence' || (webStarted && !hasText)
  const waiting = streaming && !segments.some((s) => s.text) && !webStarted // nothing received yet (not: nothing shown yet)
  const thinkingLive = received && !!reasoning && (thinkingMs == null || holding) // "Thinking" only while the server streams
  const answering = segments.some((s) => s.text) && !webSearching // text received, even if not on screen yet
  const mark: MarkState = !streaming ? 'idle' : answering ? 'streaming' : 'thinking'

  return (
    // --ad-gutter: the mark's column (2rem mark + 0.875rem gap). Sources hang their numerals in it, under the mark.
    <div className="flex gap-3.5 [--ad-gutter:2.875rem]">
      {/* Claude-style: the EveryDoc mark sits beside the answer and moves while it works. */}
      <LogoMark size={32} state={mark} enter={live} className="-mt-0.5" />
      <article className="min-w-0 flex-1 font-serif text-[0.9375rem] leading-[1.8125rem] text-fg" aria-busy={streaming}>
        {reasoning && <ThinkingBlock text={reasoning.slice(0, thoughtShown)} live={thinkingLive} startedAt={thinkingStartedAt} ms={thinkingMs} />}
        {waiting && !reasoning && <WaitingLine />}

        {abstained && !hasText ? (
          <p>{abstainText(webSearching, web)}</p>
        ) : (
          !waiting &&
          (hasText || !error) && (
            <AnswerMarkdown id={id} segs={segs} partial={streaming} animate={animating} stillBefore={firstShown} />
          )
        )}

        {segs.some((s) => s.retracted) && !streaming && (
          <p className="mt-2 font-sans text-[0.8125rem] text-muted">
            Struck-through text was removed because it couldn’t be verified against the document.
          </p>
        )}
        {status === 'stopped' && (
          <p className={`flex items-center gap-2 font-sans text-[0.8125rem] text-muted ${hasText ? 'mt-2' : ''}`}>
            <Square size={10} fill="currentColor" aria-hidden />
            {hasText ? 'Response stopped. Only verified sentences are kept.' : 'Response stopped.'}
          </p>
        )}
        {error && (
          // Sits on the mark's first line when nothing else was said, so the reply reads as a reply.
          <p role="alert" className={`flex gap-2 font-sans text-[0.9375rem] leading-6 text-fg/90 ${hasText ? 'mt-2' : 'pt-[3px]'}`}>
            <CircleAlert size={16} className="mt-1 shrink-0 text-danger" aria-hidden />
            <span>{error}</span>
          </p>
        )}

        {sources.length > 0 && !streaming && (
          <div className="-ml-[var(--ad-gutter)] mt-4 font-sans">
            {(expanded ? sources : sources.slice(0, SHOWN)).map(({ n, c }) => (
              <SourceQuote key={n} id={id} n={n} citation={c} />
            ))}
            {sources.length > SHOWN && (
              <button
                onClick={() => setExpanded((v) => !v)}
                className="ml-[var(--ad-gutter)] mt-1 flex items-center gap-1 pl-[14px] text-[0.8125rem] text-muted hover:text-fg"
              >
                <ChevronDown size={14} className={expanded ? 'rotate-180' : ''} />
                {expanded ? 'Show fewer sources' : `Show all ${sources.length} sources`}
              </button>
            )}
          </div>
        )}

        {suggestion && !followups?.length && hasText && !streaming && (
          // The bulb hangs in the gutter like the source numerals, so the hint lines up with the answer text.
          <p className="-ml-[var(--ad-gutter)] mt-4 grid grid-cols-[var(--ad-gutter)_minmax(0,1fr)] font-sans text-[0.875rem] leading-[1.375rem] text-muted">
            <Lightbulb size={15} className="mr-3.5 mt-[3px] justify-self-end text-accent" aria-hidden />
            <span>
              <span className="sr-only">Suggestion: </span>
              <MathText text={suggestion} />
            </span>
          </p>
        )}

        <WebAnswer web={web} searching={webSearching} />

        {/* Under the whole answer (web part included), so they read as what to ask next. */}
        {followups?.length && onAsk && hasText && !streaming ? <Followups questions={followups} onAsk={onAsk} /> : null}

        {hasText && !streaming && (
          // Actions and the answer's time share one row: the time sits at its far end.
          <div className="-ml-1.5 mt-3 flex flex-wrap items-center gap-0.5 font-sans">
            {/* Order: thumbs up, thumbs down, copy, share, rewrite. Without a saved answer id only Copy shows. */}
            {sessionId ? (
              <AnswerFeedback
                sessionId={sessionId}
                messageId={id}
                initial={feedback}
                onSaved={(f) => onFeedback?.(id, f)}
                after={
                  <>
                    <CopyButton text={answerText(segs)} label="Copy" />
                    {onShare && (
                      <ActionButton label="Share" onClick={onShare}>
                        <Share size={14} aria-hidden />
                      </ActionButton>
                    )}
                    {onRewrite && !abstained && <RewriteMenu onPick={onRewrite} />}
                  </>
                }
              />
            ) : (
              <CopyButton text={answerText(segs)} label="Copy" />
            )}
            {createdAt && (
              <Tooltip content={stamp(createdAt)} side="bottom" compact className="ml-auto block w-fit pl-3">
                <time dateTime={createdAt} className="font-sans text-[0.75rem] text-muted">
                  {messageTime(createdAt)}
                </time>
              </Tooltip>
            )}
          </div>
        )}

        {abstained && closest.length > 0 && (
          <div className="-ml-[var(--ad-gutter)] mt-4 font-sans">
            <p className="mb-1 pl-[var(--ad-gutter)] text-[0.8125rem] text-muted">Closest passages I checked:</p>
            {closest.map((c, i) => (
              <SourceQuote key={c.block_id} id={`${id}:closest`} n={i + 1} citation={toCitation(c)} />
            ))}
          </div>
        )}
      </article>
    </div>
  )
}
